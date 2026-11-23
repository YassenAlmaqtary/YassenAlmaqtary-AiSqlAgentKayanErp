"""Factory for creating the configured LLM provider."""

from app.core.config import Settings, get_settings
from app.llm.base import LLMProvider
from app.llm.gemini import GeminiProvider
from app.llm.groq import GroqProvider


def get_llm_provider(settings: Settings | None = None) -> LLMProvider:
    """Return the LLM provider configured via LLM_PROVIDER env var.

    Supported values:
      - "gemini" -> Google Gemini
      - "groq"   -> Groq
    """
    resolved = settings or get_settings()
    provider_name = resolved.llm_provider.lower().strip()

    if provider_name == "groq":
        return GroqProvider(resolved)
    # Default to Gemini for backwards compatibility.
    return GeminiProvider(resolved)