from fastapi import APIRouter, HTTPException, Body, Header
from fastapi.responses import StreamingResponse
import asyncio
import jwt
from pydantic import BaseModel, Field
from psycopg import Error as PsycopgError
from psycopg_pool import PoolTimeout
from sqlalchemy.exc import SQLAlchemyError
from typing import AsyncGenerator
import json
import logging
from datetime import datetime
from typing import Literal
from uuid import uuid4

from app.agent.graph import build_sql_agent
from app.llm.factory import get_llm_provider
from app.core.config import Settings, get_settings
from app.memory.service import LegacyMigrationRequired, MemoryService, get_memory_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["chat"])

class ChatRequest(BaseModel):
    query: str = Field(..., min_length=1, description="The user's natural-language question")
    user_id: str | None = Field(default=None, min_length=1, max_length=255)
    session_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=255)
    memory_enabled: bool = True

class ChatResponse(BaseModel):
    answer: str
    sql: str
    progress: str | None = None
    progress_history: list[str] | None = None
    session_id: str | None = None
    memory_warning: str | None = None


class MemorySessionSummary(BaseModel):
    session_id: str
    title: str
    created_at: datetime
    updated_at: datetime
    message_count: int


class MemorySessionMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime


class MemorySessionHistory(BaseModel):
    session_id: str
    title: str
    messages: list[MemorySessionMessage]


def _authorize_memory(user_id: str | None, authorization: str | None, settings: Settings) -> str:
    secret = settings.jwt_secret.get_secret_value()
    if (
        len(secret.encode("utf-8")) < 32
        or settings.jwt_algorithm != "HS256"
        or not settings.jwt_issuer.strip()
        or not settings.jwt_audience.strip()
        or not settings.jwt_user_id_claim.strip()
    ):
        logger.error("ERP token verification is not configured")
        raise HTTPException(status_code=503, detail="Memory authentication is not configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="A memory bearer token is required", headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = jwt.decode(
            authorization[7:],
            secret,
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["exp", "iss", "aud", settings.jwt_user_id_claim]},
        )
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired memory token", headers={"WWW-Authenticate": "Bearer"}) from exc
    token_user_id = claims[settings.jwt_user_id_claim]
    if not isinstance(token_user_id, str) or not token_user_id or len(token_user_id) > 255:
        raise HTTPException(status_code=401, detail="Invalid or expired memory token", headers={"WWW-Authenticate": "Bearer"})
    if user_id is not None and token_user_id != user_id:
        raise HTTPException(status_code=403, detail="Memory user does not match the token")
    return token_user_id


def _load_memory(request: ChatRequest) -> tuple[MemoryService | None, str, str | None]:
    if not request.memory_enabled or not request.user_id:
        return None, "", None
    try:
        memory = get_memory_service()
        if not memory.available:
            return None, "", "Memory is not configured; this request is stateless."
        return memory, memory.load(request.user_id, request.session_id).context, None
    except LegacyMigrationRequired:
        logger.exception("Legacy memory migration is required")
        return None, "", "Memory migration is required; this request is stateless."
    except (SQLAlchemyError, PsycopgError, PoolTimeout):
        logger.exception("Could not load user memory")
        return None, "", "Memory is unavailable; this request is stateless."


def _save_memory(memory: MemoryService, request: ChatRequest, answer: str) -> str | None:
    if not request.user_id:
        return None
    try:
        memory.save_turn(request.user_id, request.session_id, request.query, answer)
    except (SQLAlchemyError, PsycopgError, PoolTimeout):
        logger.exception("Could not save user memory")
        return "Memory is unavailable; this exchange may not be fully saved."
    return None


async def _stream_agent_events(
    request: ChatRequest,
    settings,
) -> AsyncGenerator[str, None]:
    """Stream LangGraph agent events as Server-Sent Events (SSE)."""
    try:
        llm = get_llm_provider(settings).get_chat_model()
        agent = build_sql_agent(llm)
        memory_service, memory_context, memory_warning = await asyncio.to_thread(_load_memory, request)
        if memory_warning:
            yield f"data: {json.dumps({'event': 'memory_warning', 'message': memory_warning}, ensure_ascii=False)}\n\n"
        state = {
            "question": request.query,
            "user_id": request.user_id,
            "session_id": request.session_id,
            "memory_enabled": request.memory_enabled,
            "memory_context": memory_context,
            "retries": 0,
        }
        final_answer = ""

        # Stream events from LangGraph as they happen
        async for event in agent.astream_events(
            state,
            version="v1",
        ):
            event_type = event.get("event", "")
            name = event.get("name", "")
            data = event.get("data", {})

            # Extract serializable UI-relevant fields from any nesting level
            clean_data: dict = {}

            def _collect(obj):
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        if k in (
                            "question",
                            "sql",
                            "answer",
                            "progress",
                            "progress_history",
                            "validation_error",
                            "error",
                            "retries",
                        ):
                            clean_data[k] = v
                        elif isinstance(v, (dict, list)):
                            _collect(v)
                elif isinstance(obj, list):
                    for item in obj:
                        _collect(item)

            _collect(data)
            if clean_data.get("answer"):
                final_answer = str(clean_data["answer"])

            # Build a clean SSE payload
            payload = {
                "event": event_type,
                "node": name,
                "data": clean_data,
            }

            yield f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"

        if memory_service and request.user_id and final_answer:
            memory_warning = await asyncio.to_thread(_save_memory, memory_service, request, final_answer)
            if memory_warning:
                yield f"data: {json.dumps({'event': 'memory_warning', 'message': memory_warning}, ensure_ascii=False)}\n\n"
        # Final completion signal
        yield f"data: {json.dumps({'event': 'complete', 'node': 'end', 'session_id': request.session_id}, ensure_ascii=False)}\n\n"

    except Exception as exc:
        logger.exception("SSE stream error: %s", exc)
        yield f"data: {json.dumps({'event': 'error', 'message': 'Agent execution failed'}, ensure_ascii=False)}\n\n"


@router.post("/chat", response_model=ChatResponse)
async def chat_endpoint(request: ChatRequest = Body(...), authorization: str | None = Header(default=None)):
    """
    Receive a natural language question, run the SQL agent,
    and return the generated SQL plus a natural language answer.
    """
    try:
        logger.info("Received chat request")

        settings = get_settings()
        if request.memory_enabled and (request.user_id or authorization):
            request.user_id = _authorize_memory(request.user_id, authorization, settings)
        get_settings.cache_clear()
        memory_service, memory_context, memory_warning = await asyncio.to_thread(_load_memory, request)

        llm = get_llm_provider(settings).get_chat_model()
        agent = build_sql_agent(llm)

        result: dict = agent.invoke(
            {
                "question": request.query,
                "user_id": request.user_id,
                "session_id": request.session_id,
                "memory_enabled": request.memory_enabled,
                "memory_context": memory_context,
                "retries": 0,
            }
        )

        answer = result.get("answer", "")
        sql = result.get("sql", "")

        if not answer:
            logger.warning("Agent returned empty answer")
            raise HTTPException(status_code=500, detail="Agent failed to produce an answer")
        if memory_service and request.user_id:
            memory_warning = await asyncio.to_thread(_save_memory, memory_service, request, answer)

        logger.info("Successfully processed chat request")
        return ChatResponse(
            answer=answer,
            sql=sql,
            progress=result.get("progress", ""),
            progress_history=result.get("progress_history", []),
            session_id=request.session_id,
            memory_warning=memory_warning,
        )

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Unexpected error in chat endpoint: {exc}")
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.post("/chat/stream")
async def chat_stream_endpoint(request: ChatRequest = Body(...), authorization: str | None = Header(default=None)):
    """
    Stream agent execution steps in real-time via Server-Sent Events (SSE).
    The Angular frontend can connect with EventSource and display each step as it happens.
    """
    try:
        logger.info("Received streaming chat request")

        settings = get_settings()
        if request.memory_enabled and (request.user_id or authorization):
            request.user_id = _authorize_memory(request.user_id, authorization, settings)
        get_settings.cache_clear()

        return StreamingResponse(
            _stream_agent_events(request, settings),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",  # Disable nginx buffering
            },
        )

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Stream endpoint error: {exc}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {exc}")


@router.delete("/memory/me")
async def delete_my_memory(authorization: str | None = Header(default=None)):
    """Delete all sessions and long-term memory belonging to the authenticated user."""
    user_id = _authorize_memory(None, authorization, get_settings())
    try:
        memory = await asyncio.to_thread(get_memory_service)
        await asyncio.to_thread(memory.delete_user, user_id)
        return {"status": "ok"}
    except (SQLAlchemyError, PsycopgError, PoolTimeout, RuntimeError):
        logger.exception("Memory deletion failed")
        raise HTTPException(status_code=503, detail="Unable to delete user memory")


@router.delete("/memory/{user_id}")
async def delete_memory(user_id: str, authorization: str | None = Header(default=None)):
    """Delete all stored memory owned by one user."""
    try:
        _authorize_memory(user_id, authorization, get_settings())
        memory = await asyncio.to_thread(get_memory_service)
        await asyncio.to_thread(memory.delete_user, user_id)
        return {"status": "ok"}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Memory deletion failed: %s", exc)
        raise HTTPException(status_code=500, detail="Unable to delete user memory") from exc


@router.get("/memory/sessions", response_model=list[MemorySessionSummary])
async def list_memory_sessions(authorization: str | None = Header(default=None)):
    """List the authenticated user's most recent saved chat sessions."""
    user_id = _authorize_memory(None, authorization, get_settings())
    try:
        memory = await asyncio.to_thread(get_memory_service)
        if not memory.available:
            raise HTTPException(status_code=503, detail="Memory is not configured")
        return await asyncio.to_thread(memory.list_sessions, user_id, 50)
    except HTTPException:
        raise
    except (SQLAlchemyError, PsycopgError, PoolTimeout, RuntimeError):
        logger.exception("Could not list memory sessions")
        raise HTTPException(status_code=503, detail="Memory sessions are unavailable")


@router.get("/memory/sessions/{session_id}", response_model=MemorySessionHistory)
async def get_memory_session(session_id: str, authorization: str | None = Header(default=None)):
    """Restore a session only when it belongs to the authenticated user."""
    user_id = _authorize_memory(None, authorization, get_settings())
    try:
        memory = await asyncio.to_thread(get_memory_service)
        if not memory.available:
            raise HTTPException(status_code=503, detail="Memory is not configured")
        session = await asyncio.to_thread(memory.get_session, user_id, session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        return session
    except HTTPException:
        raise
    except (SQLAlchemyError, PsycopgError, PoolTimeout, RuntimeError):
        logger.exception("Could not restore memory session")
        raise HTTPException(status_code=503, detail="Memory session is unavailable")


@router.delete("/memory/sessions/{session_id}")
async def delete_memory_session(session_id: str, authorization: str | None = Header(default=None)):
    """Delete one owned session and its short-term checkpoint, keeping long-term facts."""
    user_id = _authorize_memory(None, authorization, get_settings())
    try:
        memory = await asyncio.to_thread(get_memory_service)
        deleted = await asyncio.to_thread(memory.delete_session, user_id, session_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Session not found")
        return {"status": "ok"}
    except HTTPException:
        raise
    except (SQLAlchemyError, PsycopgError, PoolTimeout, RuntimeError):
        logger.exception("Could not delete memory session")
        raise HTTPException(status_code=503, detail="Unable to delete memory session")
