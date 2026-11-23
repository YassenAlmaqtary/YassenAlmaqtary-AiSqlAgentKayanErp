"""LLM provider abstraction."""

from abc import ABC, abstractmethod
from typing import Any


class LLMProvider(ABC):
    """Common interface for LLM providers."""

    @abstractmethod
    def get_chat_model(self) -> Any:
        """Return a LangChain chat model instance."""
        raise NotImplementedError