from fastapi import APIRouter, HTTPException, Body
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from typing import Optional, AsyncGenerator
import asyncio
import json
import logging

from app.agent.graph import build_sql_agent
from app.llm.factory import get_llm_provider
from app.core.config import get_settings

logger = logging.getLogger(__name__)

router = APIRouter(tags=["chat"])

class ChatRequest(BaseModel):
    query: str = Field(..., min_length=1, description="The user's natural-language question")

class ChatResponse(BaseModel):
    answer: str
    sql: str
    progress: str | None = None
    progress_history: list[str] | None = None


async def _stream_agent_events(
    question: str,
    settings,
) -> AsyncGenerator[str, None]:
    """Stream LangGraph agent events as Server-Sent Events (SSE)."""
    try:
        llm = get_llm_provider(settings).get_chat_model()
        agent = build_sql_agent(llm)

        # Stream events from LangGraph as they happen
        async for event in agent.astream_events(
            {"question": question, "retries": 0},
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

            # Build a clean SSE payload
            payload = {
                "event": event_type,
                "node": name,
                "data": clean_data,
            }

            yield f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"

        # Final completion signal
        yield f"data: {json.dumps({'event': 'complete', 'node': 'end'}, ensure_ascii=False)}\n\n"

    except Exception as exc:
        logger.exception("SSE stream error: %s", exc)
        yield f"data: {json.dumps({'event': 'error', 'message': str(exc)}, ensure_ascii=False)}\n\n"


@router.post("/chat", response_model=ChatResponse)
async def chat_endpoint(request: ChatRequest = Body(...)):
    """
    Receive a natural language question, run the SQL agent,
    and return the generated SQL plus a natural language answer.
    """
    try:
        logger.info(f"Received chat question: {request.query[:100]}")

        settings = get_settings()
        get_settings.cache_clear()

        llm = get_llm_provider(settings).get_chat_model()
        agent = build_sql_agent(llm)

        result: dict = agent.invoke(
            {"question": request.query, "retries": 0}
        )

        answer = result.get("answer", "")
        sql = result.get("sql", "")

        if not answer:
            logger.warning("Agent returned empty answer")
            raise HTTPException(status_code=500, detail="Agent failed to produce an answer")

        logger.info("Successfully processed chat request")
        return ChatResponse(
            answer=answer,
            sql=sql,
            progress=result.get("progress", ""),
            progress_history=result.get("progress_history", []),
        )

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Unexpected error in chat endpoint: {exc}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {exc}")


@router.post("/chat/stream")
async def chat_stream_endpoint(request: ChatRequest = Body(...)):
    """
    Stream agent execution steps in real-time via Server-Sent Events (SSE).
    The Angular frontend can connect with EventSource and display each step as it happens.
    """
    try:
        logger.info(f"Received streaming chat question: {request.query[:100]}")

        settings = get_settings()
        get_settings.cache_clear()

        return StreamingResponse(
            _stream_agent_events(request.query, settings),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",  # Disable nginx buffering
            },
        )

    except Exception as exc:
        logger.exception(f"Stream endpoint error: {exc}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {exc}")
