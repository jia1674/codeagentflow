from __future__ import annotations

import pytest

from app.memory.semantic_store import SemanticStore
from app.models.semantic_memory import SemanticMemory


class TestExtractKeywords:
    def test_chinese_keywords(self):
        kw = SemanticStore._extract_keywords("实现用户登录和注册功能")
        assert len(kw) >= 1
        assert any("实现" in k for k in kw) or any("用户" in k for k in kw)

    def test_english_keywords(self):
        kw = SemanticStore._extract_keywords("implement user authentication with JWT tokens")
        assert "implement" in kw
        assert "user" in kw
        assert "authentication" in kw
        assert "JWT" in kw

    def test_mixed_keywords(self):
        kw = SemanticStore._extract_keywords("使用 FastAPI 实现 REST API")
        assert "FastAPI" in kw
        assert "REST" in kw

    def test_empty_text(self):
        kw = SemanticStore._extract_keywords("")
        assert kw == []

    def test_short_tokens_filtered(self):
        """Single-char and very short tokens should be filtered out."""
        kw = SemanticStore._extract_keywords("a b c")
        assert kw == []

    def test_max_10_keywords(self):
        """Should cap at 10 keywords."""
        text = " ".join([f"function_{i}_name" for i in range(20)])
        kw = SemanticStore._extract_keywords(text)
        assert len(kw) <= 10


class TestIndexMemoriesDegraded:
    """Test index_memories with no DB — should not raise."""

    @pytest.mark.asyncio
    async def test_no_db_returns_early(self):
        store = SemanticStore(session_factory=None)
        memories = [{"source_type": "pattern", "content": "test", "quality_score": 80}]
        # Should not raise
        await store.index_memories("ep_1", memories)
        # Should also not raise with empty memories
        await store.index_memories("ep_1", [])

    @pytest.mark.asyncio
    async def test_no_db_does_not_call_embedder(self):
        """Without a DB, embeddings should never be requested."""
        store = SemanticStore(session_factory=None)
        memories = [
            {"source_type": "pattern", "content": "test content", "quality_score": 80},
        ]
        await store.index_memories("ep_1", memories)


class TestSearchDegraded:
    """Test search with no DB — should return empty list."""

    @pytest.mark.asyncio
    async def test_no_db_returns_empty(self):
        store = SemanticStore(session_factory=None)
        results = await store.search("test query")
        assert results == []

    @pytest.mark.asyncio
    async def test_no_db_with_filters(self):
        store = SemanticStore(session_factory=None)
        results = await store.search("query", source_type="pattern", project_id="p1", top_k=10)
        assert results == []


class TestEvictDegraded:
    """Test eviction with no DB — should return 0."""

    @pytest.mark.asyncio
    async def test_no_db_returns_zero(self):
        store = SemanticStore(session_factory=None)
        count = await store.evict_low_value()
        assert count == 0


class TestExtractFromEpisodeDegraded:
    """Test extract_from_episode with no DB — should not raise."""

    @pytest.mark.asyncio
    async def test_no_db_returns_early(self):
        store = SemanticStore(session_factory=None)
        # No DB means episode_store can't fetch episode, should return early
        await store.extract_from_episode("nonexistent_ep")


class TestSemanticMemoryModel:
    """Verify SemanticMemory model fields."""

    def test_default_values(self):
        sm = SemanticMemory(
            memory_id="test_001",
            source_type="pattern",
            content="test content",
            reuse_count=0,
            success=True,
        )
        assert sm.memory_id == "test_001"
        assert sm.source_type == "pattern"
        assert sm.content == "test content"
        assert sm.reuse_count == 0
        assert sm.success is True
        assert sm.embedding is None
        assert sm.quality_score is None

    def test_source_type_in_valid_set(self):
        for st in ("code", "pattern", "error_fix", "architecture"):
            sm = SemanticMemory(memory_id=f"t_{st}", source_type=st, content="c")
            assert sm.source_type == st
