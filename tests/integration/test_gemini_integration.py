"""Integration test for Gemini provider (requires network + API key)."""

import os

import pytest
from dotenv import load_dotenv

load_dotenv()

from app.core.config import get_settings
from app.llm.factory import get_llm_provider


@pytest.mark.skipif(
    not os.getenv("GOOGLE_API_KEY", "").strip(),
    reason="GOOGLE_API_KEY not set",
)
def test_gemini_invoke_simple() -> None:
    get_settings.cache_clear()
    settings = get_settings()
    provider = get_llm_provider(settings)
    model = provider.get_chat_model()
    response = model.invoke("Say hello in one word.")
    assert response is not None
    assert getattr(response, "content", None) is not None