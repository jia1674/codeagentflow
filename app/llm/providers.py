from __future__ import annotations

import asyncio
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
        max_context_tokens: int = 65536,
    ):
        self.provider = provider
        self.model_name = model_name
        self.api_key = api_key
        self.base_url = base_url
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.max_retries = max_retries
        # Total context window size — used for token budget checks.
        # Override per-provider in PROVIDER_REGISTRY or _build_client().
        self.max_context_tokens = max_context_tokens

    @abstractmethod
    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[str, dict]:
        """Return (content_text, usage_dict)."""

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> asyncio.Queue[dict]:
        """Stream tokens via an asyncio.Queue.

        Returns a queue that receives dicts:
          {"token": str}  — token delta chunks
          {"done": True, "accumulated": str, "usage": dict}  — terminal sentinel
          {"error": str}  — streaming error

        Default implementation: chunk the non-streaming result (fallback).
        """
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=1024)
        content = ""
        usage: dict = {}
        try:
            content, usage = await self.chat(messages, temperature, max_tokens)
            # Simulate token streaming by chunking the full response
            chunk_size = 4
            for i in range(0, len(content), chunk_size):
                q.put_nowait({"token": content[i:i + chunk_size]})
        except Exception as exc:
            q.put_nowait({"error": str(exc)})
        finally:
            q.put_nowait({"done": True, "accumulated": content, "usage": usage})
        return q

    @abstractmethod
    def count_tokens(self, text: str) -> int:
        """Count tokens for the given text."""

    def count_message_tokens(self, messages: list[dict[str, str]]) -> int:
        """Estimated token count for a full messages array."""
        return sum(self.count_tokens(msg.get("content", "")) for msg in messages)
