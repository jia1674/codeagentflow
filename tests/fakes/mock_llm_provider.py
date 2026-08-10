from __future__ import annotations

import asyncio
import json

from app.llm.providers import BaseLLMProvider


class MockLLMProvider(BaseLLMProvider):
    """Returns pre-scripted JSON responses for integration testing — zero network I/O."""

    def __init__(self, responses: list[tuple[str, dict]] | None = None, **kwargs):
        kwargs.setdefault("provider", "mock")
        kwargs.setdefault("model_name", "mock-model")
        kwargs.setdefault("api_key", "test")
        kwargs.setdefault("base_url", "http://test")
        self._fail_on_call: int | None = kwargs.pop("fail_on_call", None)
        super().__init__(**kwargs)
        self.responses: list[tuple[str, dict]] = list(responses or [])
        self.call_log: list[dict] = []
        self.call_count: int = 0
        self.fail_on_call: int | None = self._fail_on_call

    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[str, dict]:
        self.call_log.append({
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        })
        self.call_count += 1

        if self.fail_on_call is not None and self.call_count == self.fail_on_call:
            raise RuntimeError(f"Simulated provider failure on call #{self.call_count}")

        if self.responses:
            return self.responses.pop(0)

        return ("{}", {"input_tokens": 0, "output_tokens": 0})

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> asyncio.Queue[dict]:
        """Simulate streaming by chunking the pre-scripted response."""
        self.call_log.append({
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        })
        self.call_count += 1

        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=1024)

        if self.fail_on_call is not None and self.call_count == self.fail_on_call:
            q.put_nowait({"error": f"Simulated provider failure on call #{self.call_count}"})
            q.put_nowait({"done": True, "accumulated": "", "usage": {}})
            return q

        if self.responses:
            content, usage = self.responses.pop(0)
        else:
            content, usage = "{}", {"input_tokens": 0, "output_tokens": 0}

        # Chunk into 4-char tokens with minimal delay
        for i in range(0, len(content), 4):
            q.put_nowait({"token": content[i:i + 4]})
        q.put_nowait({"done": True, "accumulated": content, "usage": usage})
        return q

    def count_tokens(self, text: str) -> int:
        return max(1, len(text) // 4)

    @classmethod
    def from_responses(cls, *json_strings: str, **kwargs) -> MockLLMProvider:
        """Factory: convert a list of JSON strings into (content, usage) tuples."""
        responses = [
            (js, {"input_tokens": 10, "output_tokens": len(js) // 4})
            for js in json_strings
        ]
        return cls(responses=responses, **kwargs)
