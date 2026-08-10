from __future__ import annotations

from typing import Optional


class TokenCounter:
    """Token counting with model-aware dispatch."""

    OPENAI_PREFIXES = ("gpt-", "o1-", "o3-")

    @staticmethod
    def count(text: str, model: str = "gpt-4o") -> int:
        if model.startswith(TokenCounter.OPENAI_PREFIXES):
            return TokenCounter._tiktoken_count(text, model)
        return TokenCounter._char_estimate(text)

    @staticmethod
    def count_messages(messages: list[dict], model: str = "gpt-4o") -> int:
        total = 0
        for msg in messages:
            content = msg.get("content", "")
            if isinstance(content, str):
                total += TokenCounter.count(content, model)
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and "text" in part:
                        total += TokenCounter.count(part["text"], model)
        total += len(messages) * 3
        total += 3
        return total

    @staticmethod
    def _tiktoken_count(text: str, model: str) -> int:
        try:
            import tiktoken

            enc = tiktoken.encoding_for_model(model)
        except (KeyError, ImportError):
            return TokenCounter._char_estimate(text)
        return len(enc.encode(text))

    @staticmethod
    def _char_estimate(text: str) -> int:
        return max(1, len(text) // 4)

    @staticmethod
    def estimate(text: str) -> int:
        """Fast character-based token estimate (no model dispatch)."""
        return TokenCounter._char_estimate(text)
