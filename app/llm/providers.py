from __future__ import annotations

from abc import ABC, abstractmethod


class BaseLLMProvider(ABC):
    """Abstract provider interface — all LLM backends implement this."""

    def __init__(
        self,
        provider: str,
        model_name: str,
        api_key: str,
        base_url: str,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        timeout: int = 60,
        max_retries: int = 2,
    ):
        self.provider = provider
        self.model_name = model_name
        self.api_key = api_key
        self.base_url = base_url
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.max_retries = max_retries

    @abstractmethod
    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[str, dict]:
        """Return (content_text, usage_dict)."""

    @abstractmethod
    def count_tokens(self, text: str) -> int:
        """Count tokens for the given text."""

    def count_message_tokens(self, messages: list[dict[str, str]]) -> int:
        """Estimated token count for a full messages array."""
        return sum(self.count_tokens(msg.get("content", "")) for msg in messages)
