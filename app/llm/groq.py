"""Groq LLM provider."""

from langchain_groq import ChatGroq

from app.core.config import Settings
from app.llm.base import LLMProvider


class GroqProvider(LLMProvider):
    """LLM provider backed by Groq."""

    def __init__(self, settings: Settings):
        self._settings = settings

    def get_chat_model(self) -> ChatGroq:
        if not self._settings.groq_api_key.strip():
            raise ValueError(
                "GROQ_API_KEY is required when using the Groq provider."
            )
        return ChatGroq(
            model=self._settings.groq_model,
            temperature=self._settings.llm_temperature,
            api_key=self._settings.groq_api_key,
        )