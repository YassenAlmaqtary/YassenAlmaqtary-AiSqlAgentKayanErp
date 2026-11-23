"""Google Gemini LLM provider."""

from langchain_google_genai import ChatGoogleGenerativeAI

from app.core.config import Settings
from app.llm.base import LLMProvider


class GeminiProvider(LLMProvider):
    """LLM provider backed by Google Gemini."""

    def __init__(self, settings: Settings):
        self._settings = settings

    def get_chat_model(self) -> ChatGoogleGenerativeAI:
        if not self._settings.google_api_key.strip():
            raise ValueError(
                "GOOGLE_API_KEY is required when using the Gemini provider."
            )
        return ChatGoogleGenerativeAI(
            model=self._settings.gemini_model,
            temperature=self._settings.llm_temperature,
            google_api_key=self._settings.google_api_key,
        )