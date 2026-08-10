from __future__ import annotations

import logging
import re

from app.core.config import get_settings
from app.llm.token_counter import TokenCounter

logger = logging.getLogger(__name__)


class ContextCompressor:
    """
    Four-step compression pipeline:
      1. Redundancy filter — remove duplicate code blocks / stack traces
      2. Sliding window — keep most recent entries, drop oldest
      3. LLM summary — call lightweight model to summarize long content
      4. Force truncation — proportional cut if still over limit
    """

    def __init__(self, llm_manager=None):
        self.llm = llm_manager
        self.settings = get_settings()

    async def compress_short_layer(self, layer, max_tokens: int = 3000) -> str:
        """Compress the short-term layer, returning compressed text."""
        text = layer.full_text

        if not text or TokenCounter.estimate(text) <= max_tokens:
            return text

        text = self._step1_redundancy_filter(text)
        if TokenCounter.estimate(text) <= max_tokens:
            layer.is_compressed = True
            layer.compressed_text = text
            return text

        text = self._step2_sliding_window(text, max_tokens)
        if TokenCounter.estimate(text) <= max_tokens:
            layer.is_compressed = True
            layer.compressed_text = text
            return text

        text = await self._step3_llm_summary(text, max_tokens)
        if TokenCounter.estimate(text) <= max_tokens:
            layer.is_compressed = True
            layer.compressed_text = text
            return text

        text = self._step4_force_truncation(text, max_tokens)
        layer.is_compressed = True
        layer.compressed_text = text
        return text

    def _step1_redundancy_filter(self, text: str) -> str:
        """Remove duplicate code blocks and repeated stack traces."""

        lines = text.split("\n")
        seen_blocks: set[str] = set()
        result: list[str] = []
        in_code_block = False
        code_block_lines: list[str] = []

        for line in lines:
            if line.strip().startswith("```"):
                if in_code_block:
                    code_block_lines.append(line)
                    block_hash = "\n".join(code_block_lines)
                    if block_hash not in seen_blocks:
                        seen_blocks.add(block_hash)
                        result.extend(code_block_lines)
                    code_block_lines = []
                    in_code_block = False
                else:
                    in_code_block = True
                    code_block_lines = [line]
            elif in_code_block:
                code_block_lines.append(line)
            elif re.match(r"^\s*$", line):
                continue
            else:
                result.append(line)

        if in_code_block:
            result.extend(code_block_lines)

        return "\n".join(result)

    def _step2_sliding_window(self, text: str, max_tokens: int) -> str:
        """Keep the most recent ~max_tokens worth of content."""
        max_chars = max_tokens * 4
        if len(text) <= max_chars:
            return text
        return text[-max_chars:]

    async def _step3_llm_summary(self, text: str, max_tokens: int) -> str:
        """Use LLM to generate a concise summary of long content."""
        if self.llm is None:
            return text

        target_chars = max_tokens * 3
        prompt = (
            "请将以下代码/文本压缩为保留核心逻辑的简短摘要，"
            "字数不超过原内容的 30%：\n\n"
            f"{text[:8000]}"
        )

        try:
            content, _ = await self.llm.chat(
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=max_tokens,
            )
            if content and len(content) < len(text) * 0.8:
                return content
        except Exception as exc:
            logger.debug(f"LLM summary failed, falling back to truncation: {exc}")

        return text

    def _step4_force_truncation(self, text: str, max_tokens: int) -> str:
        """Proportional cut — keep head and tail portions."""
        max_chars = max_tokens * 4
        if len(text) <= max_chars:
            return text
        head_size = int(max_chars * 0.7)
        tail_size = int(max_chars * 0.3)
        return text[:head_size] + "\n...[truncated]...\n" + text[-tail_size:]

    def estimate_tokens(self, text: str) -> int:
        return TokenCounter.estimate(text)
