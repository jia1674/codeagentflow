from __future__ import annotations

import pytest

from app.context.compression import ContextCompressor
from app.context.layers import LayerShort


class TestCompression:
    @pytest.fixture
    def compressor(self):
        return ContextCompressor(llm_manager=None)

    def test_step1_dedup_code_blocks(self, compressor):
        text = "```\ndef foo():\n    pass\n```\n\n```\ndef foo():\n    pass\n```"
        result = compressor._step1_redundancy_filter(text)
        assert "pass" in result
        assert result.count("def foo") == 1

    def test_step1_removes_blank_lines(self, compressor):
        text = "line1\n\n\nline2\n\nline3"
        result = compressor._step1_redundancy_filter(text)
        assert result.count("\n\n\n") == 0

    def test_step2_sliding_window(self, compressor):
        long_text = ("x" * 50 + "\n") * 100  # ~1250 tokens
        result = compressor._step2_sliding_window(long_text, max_tokens=100)
        assert len(result) <= 100 * 4

    def test_step2_noop_when_under_limit(self, compressor):
        text = "short text"
        result = compressor._step2_sliding_window(text, max_tokens=100)
        assert result == text

    def test_step4_force_truncation(self, compressor):
        long_text = "ABCDEFGH" * 1000  # 8000 chars
        result = compressor._step4_force_truncation(long_text, max_tokens=15)
        # head (42) + marker (~20) + tail (18) ≈ 80 chars; fits within safety margin
        assert "[truncated]" in result
        assert result.startswith("ABCD")
        assert result.endswith("FGH")

    def test_compress_short_layer_under_limit(self, compressor):
        layer = LayerShort()
        layer.append("short content")
        result = compressor._step2_sliding_window(layer.full_text, 3000)
        assert len(result) <= len("short content") + 10

    def test_compress_short_layer_sliding_window(self, compressor):
        layer = LayerShort()
        long_content = ("code line " * 50 + "\n") * 50
        layer.full_text = long_content
        layer.token_count = len(long_content) // 4
        result = compressor._step2_sliding_window(layer.full_text, max_tokens=100)
        assert len(result) <= 400

    def test_estimate_tokens(self, compressor):
        assert compressor.estimate_tokens("hello") == 1
        assert compressor.estimate_tokens("hello world") == 2
        assert compressor.estimate_tokens("") == 1


class TestCompressionPipeline:
    def test_full_pipeline_no_llm(self):
        compressor = ContextCompressor(llm_manager=None)
        layer = LayerShort()
        layer.MAX_TOKENS = 50
        layer.full_text = "redundant\nredundant\n" + ("actual_code\n" * 100)
        layer.token_count = len(layer.full_text) // 4

        import asyncio

        async def run():
            result = await compressor.compress_short_layer(layer, max_tokens=50)
            assert layer.is_compressed
            assert len(result) <= 200
            return result

        asyncio.get_event_loop().run_until_complete(run())
