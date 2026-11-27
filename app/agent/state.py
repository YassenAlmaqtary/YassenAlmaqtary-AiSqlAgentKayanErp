"""LangGraph state definition for the SQL agent."""

from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    question: str
    user_id: str
    session_id: str
    memory_context: str
    memory_enabled: bool
    schema_summary: str
    intent: str
    sql: str
    validation_error: str
    query_result: dict[str, Any]
    answer: str
    error: str
    retries: int
    progress: str  # Human-readable step indicator for the UI
    progress_history: list[str]  # Ordered list of all steps executed