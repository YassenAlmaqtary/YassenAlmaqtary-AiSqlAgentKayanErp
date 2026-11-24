import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, AsyncIterator, Callable, Iterator, Optional

import jwt
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError
from starlette.background import BackgroundTask


load_dotenv()

_MAX_CONCURRENT_AGENT_REQUESTS = int(
    os.getenv("MAX_CONCURRENT_AGENT_REQUESTS", "10")
)
if _MAX_CONCURRENT_AGENT_REQUESTS < 1:
    raise ValueError("MAX_CONCURRENT_AGENT_REQUESTS must be at least 1.")
_agent_request_slots = asyncio.Semaphore(_MAX_CONCURRENT_AGENT_REQUESTS)


class AskResponse(BaseModel):
    output: str


@dataclass(frozen=True)
class AgentContext:
    role: str
    company_id: int


app = FastAPI(title="SQL Agent API")
bearer_scheme = HTTPBearer(auto_error=False)
logger = logging.getLogger(__name__)


def _csv_env(name: str, default: str) -> list[str]:
    raw = os.getenv(name, default)
    return [part.strip() for part in raw.split(",") if part.strip()]


app.add_middleware(
    CORSMiddleware,
    allow_origins=_csv_env("CORS_ALLOW_ORIGINS", "*"),
    allow_credentials=os.getenv("CORS_ALLOW_CREDENTIALS", "false").lower() == "true",
    allow_methods=_csv_env("CORS_ALLOW_METHODS", "*"),
    allow_headers=_csv_env("CORS_ALLOW_HEADERS", "*"),
)


def _get_jwt_settings() -> tuple[str, str]:
    secret = os.getenv("JWT_SECRET", "").strip()
    algorithm = os.getenv("JWT_ALGORITHM", "HS256").strip()
    supported_algorithms = {
        "HS256",
        "HS384",
        "HS512",
        "RS256",
        "RS384",
        "RS512",
        "ES256",
        "ES384",
        "ES512",
    }
    if algorithm not in supported_algorithms:
        raise HTTPException(status_code=500, detail="Unsupported JWT_ALGORITHM.")
    return secret, algorithm


def _extract_role(payload: dict[str, Any]) -> str:
    role_claims_raw = os.getenv(
        "JWT_ROLE_CLAIMS",
        os.getenv("JWT_ROLE_CLAIM", "role"),
    )
    role_claims = [c.strip() for c in role_claims_raw.split(",") if c.strip()]

    role_val: Optional[Any] = None
    for claim in role_claims:
        if claim in payload:
            role_val = payload.get(claim)
            break

    if isinstance(role_val, (str, int)) and not isinstance(role_val, bool):
        role = str(role_val).strip()
        if role:
            return role
    if isinstance(role_val, list) and role_val:
        first = role_val[0]
        if isinstance(first, (str, int)) and not isinstance(first, bool):
            role = str(first).strip()
            if role:
                return role

    raise HTTPException(status_code=403, detail="JWT does not include an authorized role.")


def _extract_company_id(payload: dict[str, Any]) -> int:
    claim = os.getenv("JWT_COMPANY_CLAIM", "company_id").strip() or "company_id"
    value = payload.get(claim)
    try:
        company_id = int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=403,
            detail="JWT does not include an authorized company.",
        ) from exc
    if company_id <= 0:
        raise HTTPException(
            status_code=403,
            detail="JWT does not include an authorized company.",
        )
    return company_id


@lru_cache(maxsize=1)
def _get_agent_imported():
    # Import after load_dotenv() so env vars are available.
    from agent import (
        get_agent_executor_for_role,
        get_agent_executor_for_role_with_provider,
    )  # noqa: WPS433 (runtime import)

    return (
        get_agent_executor_for_role,
        get_agent_executor_for_role_with_provider,
    )


def _get_agent_executor_or_503(role: str, company_id: int):
    get_agent_executor_for_role, _ = _get_agent_imported()
    try:
        return get_agent_executor_for_role(role, company_id)
    except OperationalError as exc:
        logger.error("Database connection failed (%s).", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Database connection failed. Contact the administrator.",
        ) from exc
    except ValueError as exc:
        logger.error("SQL access policy configuration failed (%s).", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Agent configuration is invalid. Contact the administrator.",
        ) from exc


async def _reserve_agent_request_slot() -> Callable[[], None]:
    if _agent_request_slots.locked():
        raise HTTPException(
            status_code=503,
            detail="The agent is busy. Please retry shortly.",
            headers={"Retry-After": "5"},
        )

    await _agent_request_slots.acquire()
    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            _agent_request_slots.release()

    return release


@asynccontextmanager
async def _agent_request_slot() -> AsyncIterator[None]:
    release = await _reserve_agent_request_slot()
    try:
        yield
    finally:
        release()


def _jwt_signing_key(algorithm: str, fallback_secret: str) -> str:
    if algorithm.upper().startswith(("RS", "ES")):
        pub_key = os.getenv("JWT_PUBLIC_KEY", "").strip()
        if not pub_key:
            raise HTTPException(
                status_code=500,
                detail="JWT_PUBLIC_KEY is required for asymmetric JWT algorithms.",
            )
        return pub_key.replace("\\n", "\n")
    if len(fallback_secret.encode("utf-8")) < 32:
        raise HTTPException(
            status_code=500,
            detail="JWT_SECRET must be configured with at least 32 bytes.",
        )
    return fallback_secret


def _decode_jwt(token: str) -> dict[str, Any]:
    secret, algorithm = _get_jwt_settings()
    issuer = os.getenv("JWT_ISSUER", "").strip()
    audience = os.getenv("JWT_AUDIENCE", "").strip()
    if not issuer or not audience:
        raise HTTPException(
            status_code=500,
            detail="JWT_ISSUER and JWT_AUDIENCE must be configured.",
        )
    key = _jwt_signing_key(algorithm, secret)

    options = {
        "verify_signature": True,
        "verify_exp": True,
        "verify_aud": True,
        "verify_iss": True,
        "require": ["exp", "sub", "iss", "aud"],
    }
    decode_kwargs: dict[str, Any] = {"algorithms": [algorithm], "options": options}
    if issuer:
        decode_kwargs["issuer"] = issuer
    if audience:
        decode_kwargs["audience"] = audience

    try:
        return jwt.decode(token, key, **decode_kwargs)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=401, detail="JWT expired") from exc
    except jwt.InvalidAudienceError as exc:
        raise HTTPException(status_code=401, detail="Invalid JWT audience") from exc
    except jwt.InvalidIssuerError as exc:
        raise HTTPException(status_code=401, detail="Invalid JWT issuer") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=401, detail="Invalid JWT") from exc


def _chunk_text(text: str, chunk_size: int = 200) -> Iterator[str]:
    if chunk_size <= 0:
        chunk_size = 200
    for i in range(0, len(text), chunk_size):
        yield text[i : i + chunk_size]


def _build_chunk_stream(text: str, chunk_size: int = 200) -> Iterator[str]:
    # NDJSON stream: one JSON object per line.
    for chunk in _chunk_text(text, chunk_size=chunk_size):
        yield json.dumps({"chunk": chunk, "done": False}, ensure_ascii=False) + "\n"
    yield json.dumps({"chunk": "", "done": True}, ensure_ascii=False) + "\n"


def _sse_event(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _extract_text_from_chunk(chunk_obj: Any) -> str:
    content = getattr(chunk_obj, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def _read_chunk_size(request: Request) -> int:
    raw_value = request.query_params.get(
        "chunk_size",
        os.getenv("DEFAULT_CHUNK_SIZE", "200"),
    )
    try:
        chunk_size = int(raw_value)
    except ValueError:
        chunk_size = 200
    return max(50, min(chunk_size, 2000))


def _normalize_output_text(raw: Any) -> str:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        text = raw.get("text")
        if isinstance(text, str):
            return text
        out = raw.get("output")
        if isinstance(out, str):
            return out
    if isinstance(raw, list):
        parts: list[str] = []
        for item in raw:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        if parts:
            return "\n".join(parts)
    return str(raw)


async def _invoke_with_provider(
    role: str,
    company_id: int,
    provider: str,
    query: str,
) -> str:
    _, get_with_provider = _get_agent_imported()
    fallback_executor = await run_in_threadpool(
        get_with_provider,
        role,
        company_id,
        provider,
    )
    result = await run_in_threadpool(fallback_executor.invoke, {"input": query})
    return _normalize_output_text(result.get("output", result))


async def _invoke_agent_executor(
    agent_executor,
    query: str,
    role: str,
    company_id: int,
) -> str:
    # Run blocking LangChain call in threadpool for better API responsiveness.
    try:
        result = await run_in_threadpool(agent_executor.invoke, {"input": query})
    except Exception as exc:
        message = str(exc)
        if "Request too large for model" in message or "rate_limit_exceeded" in message:
            fallback_provider = os.getenv(
                "PROMPT_TOO_LARGE_FALLBACK_PROVIDER",
                "gemini",
            ).strip().lower()
            current_provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
            can_fallback = (
                fallback_provider != current_provider
                and fallback_provider == "gemini"
                and bool(os.getenv("GOOGLE_API_KEY", "").strip())
            )
            if can_fallback:
                try:
                    return await _invoke_with_provider(
                        role=role,
                        company_id=company_id,
                        provider=fallback_provider,
                        query=query,
                    )
                except Exception as fallback_exc:
                    logger.warning(
                        "LLM fallback failed (%s).",
                        type(fallback_exc).__name__,
                    )
                    pass
            raise HTTPException(
                status_code=413,
                detail=(
                    "Prompt too large for current model limit. "
                    "Reduce query size, narrow table scope, or switch to a larger model."
                ),
            ) from exc
        if "Failed to call a function" in message:
            logger.warning("Model tool-calling failed (%s).", type(exc).__name__)
            raise HTTPException(
                status_code=502,
                detail="Model tool-calling failed. Retry or contact the administrator.",
            ) from exc
        logger.error("Agent execution failed (%s).", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Agent execution failed. Please retry later.",
        ) from exc
    return _normalize_output_text(result.get("output", result))


async def _invoke_role_agent(context: AgentContext, query: str) -> str:
    async with _agent_request_slot():
        agent_executor = _get_agent_executor_or_503(
            context.role,
            context.company_id,
        )
        return await _invoke_agent_executor(
            agent_executor,
            query,
            role=context.role,
            company_id=context.company_id,
        )


async def _build_live_sse_stream(
    agent_executor,
    query: str,
    role: str,
    company_id: int,
) -> AsyncIterator[str]:
    sent_any_chunk = False
    try:
        async for evt in agent_executor.astream_events({"input": query}, version="v1"):
            name = str(evt.get("event", ""))
            data = evt.get("data", {}) or {}

            text = ""
            if name == "on_chat_model_stream":
                text = _extract_text_from_chunk(data.get("chunk"))
            elif name == "on_llm_stream":
                text = _extract_text_from_chunk(data.get("chunk"))
            elif name == "on_llm_new_token":
                token = data.get("token") or data.get("chunk")
                if isinstance(token, str):
                    text = token

            if text:
                sent_any_chunk = True
                yield _sse_event("chunk", {"chunk": text, "done": False})

        if not sent_any_chunk:
            # Fallback for providers that do not emit token-level stream events.
            output = await _invoke_agent_executor(
                agent_executor,
                query,
                role=role,
                company_id=company_id,
            )
            if output:
                yield _sse_event("chunk", {"chunk": output, "done": False})

        yield _sse_event("done", {"chunk": "", "done": True})
    except Exception as exc:
        logger.error("Live agent stream failed (%s).", type(exc).__name__)
        yield _sse_event(
            "error",
            {"error": "تعذر إكمال الطلب. يرجى المحاولة لاحقاً.", "done": True},
        )


async def _stream_with_agent_slot(
    agent_executor,
    query: str,
    role: str,
    company_id: int,
    release: Callable[[], None],
) -> AsyncIterator[str]:
    try:
        async for event in _build_live_sse_stream(
            agent_executor,
            query,
            role,
            company_id,
        ):
            yield event
    finally:
        release()


async def _create_live_sse_response(
    context: AgentContext,
    query: str,
) -> StreamingResponse:
    release = await _reserve_agent_request_slot()
    try:
        agent_executor = _get_agent_executor_or_503(
            context.role,
            context.company_id,
        )
        return StreamingResponse(
            _stream_with_agent_slot(
                agent_executor,
                query,
                context.role,
                context.company_id,
                release,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
            background=BackgroundTask(release),
        )
    except Exception:
        release()
        raise


async def _extract_query(request: Request) -> str:
    """
    Accept multiple body formats to avoid 422 during manual Postman testing:
    - JSON: {"query":"..."} or {"question":"..."}
    - Raw text: "..."
    - Loose object-like text with single quotes: {'query':'...'}
    """
    raw_bytes = await request.body()
    raw_text = raw_bytes.decode("utf-8", errors="ignore").strip()

    if not raw_text:
        raise HTTPException(status_code=400, detail="Request body is empty.")

    try:
        payload = await request.json()
    except Exception:
        payload = None

    if isinstance(payload, dict):
        query_val = payload.get("query") or payload.get("question")
        if isinstance(query_val, str) and query_val.strip():
            return query_val.strip()
        raise HTTPException(
            status_code=400,
            detail="JSON body must include non-empty 'query' (or 'question').",
        )

    # Fallback for non-JSON or loosely formatted object-like text.
    m = re.search(
        r"""['"]?(query|question)['"]?\s*:\s*['"](.+?)['"]""",
        raw_text,
        re.S,
    )
    if m and m.group(2).strip():#
        return m.group(2).strip()

    return raw_text


def _enforce_arabic_query(query: str) -> str:
    suffix = os.getenv(
        "ARABIC_RESPONSE_SUFFIX",
        "أجب باللغة العربية الفصحى فقط. لا تستخدم الإنجليزية إلا إذا طلبتُ ذلك صراحة.",
    ).strip()
    base = (query or "").strip()
    if not base:
        return base
    return f"{base}\n\n{suffix}"


async def _get_request_query(request: Request) -> str:
    return _enforce_arabic_query(await _extract_query(request))


async def _get_authenticated_context(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> AgentContext:
    if not creds or not creds.credentials:
        raise HTTPException(status_code=401, detail="Missing Authorization: Bearer <token>")
    payload = _decode_jwt(creds.credentials)
    return AgentContext(
        role=_extract_role(payload),
        company_id=_extract_company_id(payload),
    )


def _require_insecure_endpoint_enabled() -> None:
    enabled = os.getenv("ENABLE_INSECURE_ENDPOINTS", "false").strip().lower()
    if enabled not in {"1", "true", "yes"}:
        raise HTTPException(status_code=404, detail="Not found.")


def _default_agent_context() -> AgentContext:
    role = os.getenv("DEFAULT_ROLE", "").strip()
    try:
        company_id = int(os.getenv("DEFAULT_TENANT_ID", ""))
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Development agent context is not configured.",
        ) from exc
    if not role or company_id <= 0:
        raise HTTPException(
            status_code=503,
            detail="Development agent context is not configured.",
        )
    return AgentContext(role=role, company_id=company_id)


async def _answer_request(
    request: Request,
    context: AgentContext,
) -> AskResponse | StreamingResponse:
    query = await _get_request_query(request)
    stream = request.query_params.get("stream", "false").lower() == "true"
    output = await _invoke_role_agent(context, query)

    if stream:
        return StreamingResponse(
            _build_chunk_stream(output, chunk_size=_read_chunk_size(request)),
            media_type="application/x-ndjson",
        )
    return AskResponse(output=output)


async def _chunk_request(
    request: Request,
    context: AgentContext,
) -> StreamingResponse:
    query = await _get_request_query(request)
    chunk_size = _read_chunk_size(request)
    output = await _invoke_role_agent(context, query)
    return StreamingResponse(
        _build_chunk_stream(output, chunk_size=chunk_size),
        media_type="application/x-ndjson",
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
async def ask(
    request: Request,
    context: AgentContext = Depends(_get_authenticated_context),
) -> AskResponse:
    return await _answer_request(request, context)


@app.post("/ask_without_jwt", response_model=AskResponse)
async def ask_without_jwt(request: Request) -> AskResponse:
    """
    Local development endpoint; disabled unless explicitly enabled.
    """
    _require_insecure_endpoint_enabled()
    return await _answer_request(request, _default_agent_context())





@app.post("/ask_chunk")
async def ask_chunk(
    request: Request,
    context: AgentContext = Depends(_get_authenticated_context),
) -> StreamingResponse:
    return await _chunk_request(request, context)


@app.post("/ask_chunk_without_jwt")
async def ask_chunk_without_jwt(request: Request) -> StreamingResponse:
    _require_insecure_endpoint_enabled()
    return await _chunk_request(request, _default_agent_context())


@app.post("/ask_live_stream")
async def ask_live_stream(
    request: Request,
    context: AgentContext = Depends(_get_authenticated_context),
):
    query = await _get_request_query(request)
    return await _create_live_sse_response(context, query)


@app.post("/ask_live_stream_without_jwt")
async def ask_live_stream_without_jwt(request: Request):
    _require_insecure_endpoint_enabled()
    query = await _get_request_query(request)
    return await _create_live_sse_response(_default_agent_context(), query)

