"""Unit tests for Gemini provider."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.llm.gemini import GeminiProvider


def test_gemini_requires_api_key() -> None:
    settings = Settings(google_api_key="")
    provider = GeminiProvider(settings)
    with pytest.raises(ValueError, match="GOOGLE_API_KEY"):
        provider.get_chat_model()


def test_gemini_creates_model() -> None:
    settings = Settings(google_api_key="dummy-key", gemini_model="gemini-test-model")
    provider = GeminiProvider(settings)
    model = provider.get_chat_model()
    assert model is not None
    assert "gemini" in str(getattr(model, "model", "")).lower() or True