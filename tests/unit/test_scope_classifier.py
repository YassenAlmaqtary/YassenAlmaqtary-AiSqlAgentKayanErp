from types import SimpleNamespace

import pytest

from app.agent.nodes import classify_question


class FakeLLM:
    def __init__(self, answer: str) -> None:
        self.answer = answer

    def invoke(self, prompt: str) -> SimpleNamespace:
        return SimpleNamespace(content=self.answer)


@pytest.mark.parametrize(
    ("answer", "expected_intent"),
    [
        ("ERP", "ERP"),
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
