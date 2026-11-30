from types import SimpleNamespace

import pytest

from app.agent.graph import build_sql_agent
from app.agent.nodes import answer_memory_question, classify_question, generate_answer, generate_sql


class FakeLLM:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.prompt = ""

    def invoke(self, prompt: str) -> SimpleNamespace:
        self.prompt = prompt
        return SimpleNamespace(content=self.answer)


@pytest.mark.parametrize(
    ("answer", "expected_intent"),
    [
        ("ERP", "ERP"),
        ("MEMORY", "MEMORY"),
        ("OUT_OF_SCOPE", "OUT_OF_SCOPE"),
        ("ERP\nbut unrelated", "OUT_OF_SCOPE"),
    ],
)
def test_classify_question(answer: str, expected_intent: str) -> None:
    state = {
        "question": "كم عدد الفواتير؟",
        "schema_summary": "Table Sales_Invoices_Header: Invoice_ID",
    }

    result = classify_question(state, FakeLLM(answer))

    assert result["intent"] == expected_intent
    if expected_intent == "OUT_OF_SCOPE":
        assert "ERP" in result["answer"]


def test_customer_count_is_explicitly_in_scope_when_schema_has_customer_table() -> None:
    llm = FakeLLM("ERP")

    result = classify_question(
        {
            "question": "كم عدد العملاء؟",
            "schema_summary": "Table Customers: Customer_ID, Customer_Name",
        },
        llm,
    )

    assert result["intent"] == "ERP"
    assert '"كم عدد العملاء؟"' in llm.prompt
    assert "customer/client table" in llm.prompt


def test_memory_recall_answers_from_saved_context_without_running_sql(monkeypatch) -> None:
    import app.agent.graph as graph_module

    monkeypatch.setattr(
        graph_module,
        "analyze_question",
        lambda state: {**state, "schema_summary": "Table Customers"},
    )

    class MemoryRecallLLM:
        def invoke(self, prompt: str) -> SimpleNamespace:
            if prompt.startswith("Classify the user question"):
                return SimpleNamespace(content="MEMORY")
            return SimpleNamespace(content="ذكرت أنك تعمل في المبيعات.")

    context = "حقائق صرّح بها المستخدم:\n- أنا أعمل في المبيعات."
    result = build_sql_agent(MemoryRecallLLM()).invoke(
        {
            "question": "هل تذكر أين أعمل؟",
            "memory_context": context,
        }
    )

    assert result["intent"] == "MEMORY"
    assert result["answer"] == "ذكرت أنك تعمل في المبيعات."
    assert "sql" not in result


def test_memory_recall_does_not_invent_when_context_is_empty() -> None:
    llm = FakeLLM("لا ينبغي استدعاء النموذج")
    result = answer_memory_question(
        {"question": "هل تذكر أين أعمل؟", "memory_context": ""},
        llm,
    )

    assert result["answer"] == "لا توجد لدي معلومة محفوظة عن ذلك."
    assert llm.prompt == ""


def test_elliptical_erp_followup_uses_previous_context() -> None:
    context = "- المستخدم: كم عدد العملاء؟\n  الوكيل: عدد العملاء خمسة."
    state = {
        "question": "ومنهم؟",
        "schema_summary": "Table Customers: Customer_ID, Customer_Name",
        "memory_context": context,
    }

    classifier = FakeLLM("ERP")
    result = classify_question(state, classifier)
    assert result["intent"] == "ERP"
    assert context in classifier.prompt
    assert "short or incomplete follow-ups" in classifier.prompt

    sql_generator = FakeLLM("SELECT TOP 5 Customer_Name FROM Customers")
    result = generate_sql(state, sql_generator)
    assert result["sql"] == "SELECT TOP 5 Customer_Name FROM Customers"
    assert context in sql_generator.prompt
    assert "customer records" in sql_generator.prompt


def test_generate_sql_uses_count_star_for_total_record_counts() -> None:
    llm = FakeLLM("SELECT COUNT(*) AS CustomerCount FROM Customers")

    result = generate_sql(
        {
            "question": "كم عدد العملاء؟",
            "schema_summary": "Table Customers: Coust_ID",
        },
        llm,
    )

    assert result["sql"] == "SELECT COUNT(*) AS CustomerCount FROM Customers"
    assert "use COUNT(*) rather than COUNT(column)" in llm.prompt
    assert "Do not add filters unless the user asks for them" in llm.prompt


def test_generate_answer_requests_chat_friendly_plain_text_rows() -> None:
    llm = FakeLLM("تم العثور على فاتورتين.\n\n1. رقم الفاتورة: 11500")
    result = generate_answer(
        {
            "question": "اعرض الفواتير",
            "sql": "SELECT TOP 2 Invoice_ID FROM Sales_Invoices_Header",
            "query_result": {
                "rows": [{"Invoice_ID": 11500}],
                "row_count": 1,
                "truncated": False,
            },
        },
        llm,
    )

    assert result["answer"].startswith("تم العثور")
    assert "Never output an ASCII table" in llm.prompt
    assert "short labeled lines" in llm.prompt
    assert "narrow chat window" in llm.prompt
    assert "show every row present in the SQL result" in llm.prompt
    assert "at most 5" not in llm.prompt


def test_generate_answer_preserves_database_count_without_llm_rephrasing() -> None:
    llm = FakeLLM("عدد العملاء هو صفر. العدد: 0")
    result = generate_answer(
        {
            "question": "كم عدد العملاء؟",
            "sql": "SELECT COUNT(Coust_ID) AS CustomerCount FROM Customers",
            "query_result": {
                "rows": [{"CustomerCount": 6}],
                "row_count": 1,
                "truncated": False,
            },
        },
        llm,
    )

    assert result["answer"] == "العدد هو 6."
    assert llm.prompt == ""
