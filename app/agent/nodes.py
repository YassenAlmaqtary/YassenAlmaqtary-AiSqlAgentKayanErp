"""Workflow nodes for the SQL agent."""

import json
import logging
import re
from typing import Any

from langchain_core.language_models import BaseChatModel

from app.core.config import get_settings
from app.database.connection import get_engine
from app.database.schema import get_schema_summary
from app.database.sql_executor import execute_readonly_query
from app.database.sql_validator import SQLValidationError, validate_read_only_sql

from .prompts import (
    CLASSIFY_QUESTION_PROMPT,
    GENERATE_ANSWER_PROMPT,
    GENERATE_SQL_PROMPT,
    MEMORY_ANSWER_PROMPT,
)
from .state import AgentState

logger = logging.getLogger(__name__)


def _extract_sql(text: str) -> str:
    """Extract a SQL statement from LLM output."""
    text = text.strip()
    # Remove markdown code fences if present.
    fence_match = re.search(r"```(?:sql)?\s*(.*?)```", text, re.S | re.I)
    if fence_match:
        text = fence_match.group(1).strip()
    # Take first statement-like chunk.
    return text.strip().rstrip(";") + (";" if False else "")


def _set_progress(state: AgentState, step: str) -> AgentState:
    """Helper to update the progress field and append to history."""
    history = list(state.get("progress_history", []))
    history.append(step)
    return {**state, "progress": step, "progress_history": history}


def analyze_question(state: AgentState) -> AgentState:
    """Fetch schema summary and store it in state."""
    logger.info("[Node: analyze_question] Starting schema discovery")
    state = _set_progress(state, "🔍 جاري تحليل السؤال واستدعاء مخطط قاعدة البيانات...")
    engine = get_engine()
    try:
        schema = get_schema_summary(engine)
    except Exception as exc:  # pragma: no cover - defensive
        schema = ""
        logger.error("[Node: analyze_question] Failed: %s", exc)
        return {**state, "schema_summary": schema, "error": str(exc), "progress": "❌ فشل في استدعاء المخطط"}
    logger.info("[Node: analyze_question] Schema length: %d chars", len(schema))
    return {**state, "schema_summary": schema, "progress": "✅ تم استدعاء المخطط بنجاح"}


def classify_question(state: AgentState, llm: BaseChatModel) -> AgentState:
    """Classify whether a question belongs to the ERP database scope."""
    state = _set_progress(state, "🎯 جاري التحقق من نطاق السؤال...")
    prompt = CLASSIFY_QUESTION_PROMPT.format(
        schema=state.get("schema_summary", ""),
        memory_context=state.get("memory_context", ""),
        question=state.get("question", ""),
    )

    try:
        response = llm.invoke(prompt)
        content = getattr(response, "content", str(response)).strip().upper()
        intent = content if content in {"ERP", "MEMORY", "OUT_OF_SCOPE"} else "OUT_OF_SCOPE"
    except Exception as exc:
        logger.error("[Node: classify_question] Classification error: %s", exc)
        intent = "OUT_OF_SCOPE"

    if intent == "ERP":
        return {**state, "intent": "ERP", "progress": "✅ السؤال مرتبط بـ ERP"}
    if intent == "MEMORY":
        return {**state, "intent": "MEMORY", "progress": "✅ جاري استرجاع الذاكرة"}
    return {
        **state,
        "intent": "OUT_OF_SCOPE",
        "answer": "لا يمكنني المساعدة في هذا السؤال؛ هذا المساعد مخصص للاستعلام عن بيانات ERP فقط.",
        "progress": "⚠️ السؤال خارج نطاق نظام ERP",
    }


def answer_memory_question(state: AgentState, llm: BaseChatModel) -> AgentState:
    """Answer personal-memory questions only from saved user context."""
    state = _set_progress(state, "🧠 جاري البحث في الذاكرة المحفوظة...")
    memory_context = state.get("memory_context", "").strip()
    if not memory_context:
        return {
            **state,
            "answer": "لا توجد لدي معلومة محفوظة عن ذلك.",
            "progress": "✅ اكتمل البحث في الذاكرة",
        }

    prompt = MEMORY_ANSWER_PROMPT.format(
        question=state.get("question", ""),
        memory_context=memory_context,
    )
    try:
        response = llm.invoke(prompt)
        answer = str(getattr(response, "content", response)).strip()
    except Exception:
        logger.exception("[Node: answer_memory_question] Memory answer generation failed")
        answer = "تعذّر استرجاع المعلومة من الذاكرة حالياً."
    return {
        **state,
        "answer": answer or "لا توجد لدي معلومة محفوظة عن ذلك.",
        "progress": "✅ اكتمل البحث في الذاكرة",
    }


def generate_sql(state: AgentState, llm: BaseChatModel) -> AgentState:
    """Generate a SQL query from the question and schema."""
    logger.info("[Node: generate_sql] Generating SQL from LLM...")
    state = _set_progress(state, "📝 جاري توليد أمر SQL بواسطة النموذج اللغوي...")
    prompt = GENERATE_SQL_PROMPT.format(
        schema=state.get("schema_summary", ""),
        memory_context=state.get("memory_context", ""),
        question=state.get("question", ""),
    )
    try:
        response = llm.invoke(prompt)
        content = getattr(response, "content", str(response))
        sql = _extract_sql(str(content))
        logger.info("[Node: generate_sql] Generated SQL")
    except Exception as exc:
        logger.error("[Node: generate_sql] LLM error: %s", exc)
        return {**state, "sql": "", "error": f"LLM error: {exc}", "progress": "❌ فشل في توليد الأمر"}
    return {**state, "sql": sql, "validation_error": "", "error": "", "progress": "✅ تم توليد الأمر بنجاح"}


def validate_sql(state: AgentState) -> AgentState:
    """Validate the generated SQL (read-only)."""
    sql = (state.get("sql") or "").strip()
    if not sql:
        logger.warning("[Node: validate_sql] Empty SQL generated")
        return {**state, "validation_error": "Empty SQL generated.", "progress": "❌ الأمر فارغ"}
    logger.info("[Node: validate_sql] Validating SQL")
    state = _set_progress(state, "🛡️ جاري التحقق من صحة أمر SQL (읽ة فقط)...")
    try:
        validate_read_only_sql(sql)
    except SQLValidationError as exc:
        retries = state.get("retries", 0) + 1
        logger.warning("[Node: validate_sql] Validation error: %s", exc)
        return {**state, "validation_error": str(exc), "retries": retries, "progress": "⚠️ أمر SQL غير آمن، جاري المحاولة مرة أخرى..."}
    except Exception as exc:
        retries = state.get("retries", 0) + 1
        logger.error("[Node: validate_sql] Validation exception: %s", exc)
        return {**state, "validation_error": str(exc), "retries": retries, "progress": "❌ خطأ في التحقق من الأمر"}
    logger.info("[Node: validate_sql] SQL validation passed")
    return {**state, "validation_error": "", "progress": "✅ تم التحقق من صحة الأمر بنجاح"}


def execute_sql(state: AgentState) -> AgentState:
    """Execute the validated SQL query."""
    sql = (state.get("sql") or "").strip()
    engine = get_engine()
    logger.info("[Node: execute_sql] Executing SQL")
    state = _set_progress(state, "💾 جاري تنفيذ أمر SQL على قاعدة البيانات...")
    try:
        result = execute_readonly_query(engine, sql)
        logger.info("[Node: execute_sql] Query executed successfully")
    except Exception as exc:
        logger.error("[Node: execute_sql] Execution error: %s", exc)
        return {**state, "error": f"Execution error: {exc}", "query_result": {}, "progress": "❌ فشل في تنفيذ الأمر على قاعدة البيانات"}
    return {**state, "query_result": result, "error": "", "progress": "✅ تم تنفيذ الأمر بنجاح"}


def _format_count_answer(sql: str, result: dict[str, Any]) -> str | None:
    """Return a deterministic answer for a single-value COUNT result."""
    if not re.search(r"\bCOUNT\s*\(", sql, re.IGNORECASE):
        return None
    rows = result.get("rows")
    if not isinstance(rows, list) or len(rows) != 1:
        return None
    row = rows[0]
    if not isinstance(row, dict) or len(row) != 1:
        return None
    count = next(iter(row.values()))
    if isinstance(count, bool) or not isinstance(count, int):
        return None
    return f"العدد هو {count:,}."


def generate_answer(state: AgentState, llm: BaseChatModel) -> AgentState:
    """Generate a natural-language answer from the query result."""
    question = state.get("question", "")
    sql = state.get("sql", "")
    result = state.get("query_result", {}) or {}
    error = state.get("error") or state.get("validation_error") or ""

    if error and not result:
        logger.warning("[Node: generate_answer] Returning error answer: %s", error)
        return {**state, "answer": f"تعذّر تنفيذ الطلب: {error}", "progress": "❌ تعذّر تنفيذ الطلب"}

    logger.info("[Node: generate_answer] Generating final answer from result...")
    state = _set_progress(state, "💬 جاري توليد الإجابة النهائية باللغة العربية...")
    count_answer = _format_count_answer(sql, result)
    if count_answer is not None:
        return {**state, "answer": count_answer, "progress": "✅ اكتملت المعالجة بنجاح"}
    try:
        result_text = json.dumps(result, ensure_ascii=False, default=str)
    except Exception:
        result_text = str(result)

    prompt = GENERATE_ANSWER_PROMPT.format(
        question=question,
        sql=sql,
        result=result_text,
        memory_context=state.get("memory_context", ""),
    )
    try:
        response = llm.invoke(prompt)
        content = getattr(response, "content", str(response))
        answer = str(content).strip()
        logger.info("[Node: generate_answer] Answer generated")
    except Exception as exc:
        answer = f"تعذّر توليد الإجابة: {exc}"
        logger.error("[Node: generate_answer] Answer generation error: %s", exc)
    return {**state, "answer": answer, "progress": "✅ اكتملت المعالجة بنجاح"}