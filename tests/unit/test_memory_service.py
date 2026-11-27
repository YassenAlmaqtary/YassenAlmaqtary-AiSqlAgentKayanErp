from app.core.config import Settings
from app.memory.service import MemoryService, _extract_explicit_facts, _extract_explicit_preferences, _redact_sensitive


def test_memory_is_disabled_without_service_database() -> None:
    service = MemoryService(Settings(memory_database_url=""))

    assert not service.available
    assert service.load("user-a", "session-a").context == ""


def test_only_explicit_fact_phrases_are_extracted() -> None:
    assert _extract_explicit_facts("تذكر أنني أفضل الإجابات المختصرة") == [
        "أنني أفضل الإجابات المختصرة"
    ]
    assert _extract_explicit_facts("انا اعمل في المبيعات واريد تقرير عليها") == [
        "اعمل في المبيعات واريد تقرير عليها"
    ]
    assert _extract_explicit_facts("ما هي مبيعات اليوم؟") == []


def test_preference_is_extracted_from_conversation() -> None:
    assert _extract_explicit_preferences("أفضل الإجابات المختصرة") == ["الإجابات المختصرة"]
    assert _extract_explicit_preferences("افضل الإجابات المختصرة") == ["الإجابات المختصرة"]


def test_redaction_masks_common_sensitive_data():
    text = "email user@example.com password=abc123 Bearer secret.token 4111 1111 1111 1111"
    redacted = _redact_sensitive(text)
    assert "user@example.com" not in redacted
    assert "abc123" not in redacted
    assert "secret.token" not in redacted
    assert "4111" not in redacted
    assert "[REDACTED]" in redacted
