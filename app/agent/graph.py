"""LangGraph workflow for the SQL agent."""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph

from .nodes import (
    analyze_question,
    answer_memory_question,
    classify_question,
    execute_sql,
    generate_answer,
    generate_sql,
    validate_sql,
)
from .state import AgentState


def build_sql_agent(llm: BaseChatModel) -> Any:
    """Build and compile the SQL agent workflow."""

    def _generate_sql(state: AgentState) -> AgentState:
        return generate_sql(state, llm)

    def _generate_answer(state: AgentState) -> AgentState:
        return generate_answer(state, llm)

    def _answer_memory_question(state: AgentState) -> AgentState:
        return answer_memory_question(state, llm)

    def _classify_question(state: AgentState) -> AgentState:
        return classify_question(state, llm)

    def _route_after_classify(state: AgentState) -> str:
        if state.get("intent") == "ERP":
            return "generate_sql"
        if state.get("intent") == "MEMORY":
            return "memory_answer"
        return "scope_answer"

    def _route_after_validate(state: AgentState) -> str:
        if state.get("validation_error"):
            if state.get("retries", 0) < 2:
                return "generate_sql"
            return "generate_answer"
        return "execute_sql"

    graph = StateGraph(AgentState)
    graph.add_node("analyze_question", analyze_question)
    graph.add_node("classify_question", _classify_question)
    graph.add_node("memory_answer", _answer_memory_question)
    graph.add_node("generate_sql", _generate_sql)
    graph.add_node("validate_sql", validate_sql)
    graph.add_node("execute_sql", execute_sql)
    graph.add_node("generate_answer", _generate_answer)
    graph.add_node("scope_answer", lambda state: state)

    graph.add_edge(START, "analyze_question")
    graph.add_edge("analyze_question", "classify_question")
    graph.add_conditional_edges(
        "classify_question",
        _route_after_classify,
        {
            "generate_sql": "generate_sql",
            "memory_answer": "memory_answer",
            "scope_answer": "scope_answer",
        },
    )
    graph.add_edge("generate_sql", "validate_sql")
    graph.add_conditional_edges(
        "validate_sql",
        _route_after_validate,
        {
            "generate_sql": "generate_sql",
            "execute_sql": "execute_sql",
            "generate_answer": "generate_answer",
        },
    )
    graph.add_edge("execute_sql", "generate_answer")
    graph.add_edge("generate_answer", END)
    graph.add_edge("memory_answer", END)
    graph.add_edge("scope_answer", END)

    return graph.compile()