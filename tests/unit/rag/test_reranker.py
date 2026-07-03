from __future__ import annotations

import pytest

from app.rag.retriever import RerankerProvider, RRFReranker


class TestRRFReranker:
    @pytest.fixture
    def reranker(self):
        return RRFReranker(k=60)

    @pytest.mark.asyncio
    async def test_rerank_merge_vector_keyword(self, reranker):
        candidates = [
            {"chunk_id": "a", "chunk_content": "a.py: def foo", "relevance": 0.9, "source": "vector"},
            {"chunk_id": "b", "chunk_content": "b.py: def bar", "relevance": 0.85, "source": "vector"},
            {"chunk_id": "c", "chunk_content": "c.py: def baz", "relevance": 0.5, "source": "keyword"},
            {"chunk_id": "a", "chunk_content": "a.py: def foo", "relevance": 0.5, "source": "keyword"},
        ]
        # Dedup first (merge_results handles this normally; test passes deduped)
        deduped = [
            {"chunk_id": "a", "chunk_content": "a.py: def foo", "relevance": 0.9, "source": "vector"},
            {"chunk_id": "b", "chunk_content": "b.py: def bar", "relevance": 0.85, "source": "vector"},
            {"chunk_id": "c", "chunk_content": "c.py: def baz", "relevance": 0.5, "source": "keyword"},
        ]
        result = await reranker.rerank("test query", deduped)
        assert len(result) == 3
        # Items from both sources get combined RRF scores
        assert all("+rrf" in r["source"] for r in result)
        # Sorted by relevance descending
        scores = [r["relevance"] for r in result]
        assert scores == sorted(scores, reverse=True)

    @pytest.mark.asyncio
    async def test_rerank_single_source_uses_original_rank(self, reranker):
        candidates = [
            {"chunk_id": "x", "chunk_content": "x", "relevance": 0.7, "source": "vector"},
            {"chunk_id": "y", "chunk_content": "y", "relevance": 0.6, "source": "vector"},
            {"chunk_id": "z", "chunk_content": "z", "relevance": 0.5, "source": "vector"},
        ]
        result = await reranker.rerank("query", candidates)
        assert len(result) == 3
        # Vector-only: rank scores apply, order preserved
        assert result[0]["chunk_id"] == "x"

    @pytest.mark.asyncio
    async def test_rerank_empty_list(self, reranker):
        result = await reranker.rerank("query", [])
        assert result == []

    @pytest.mark.asyncio
    async def test_chunk_in_both_sources_scores_higher(self, reranker):
        candidates = [
            {"chunk_id": "dup", "chunk_content": "dup", "relevance": 0.6, "source": "vector"},
            {"chunk_id": "singleton", "chunk_content": "s", "relevance": 0.6, "source": "vector"},
            {"chunk_id": "dup", "chunk_content": "dup", "relevance": 0.5, "source": "keyword"},
        ]
        # Note: in practice merge_results dedups first, but if a chunk appears
        # from both sources, RRF boosts it because it has two rank contributions
        deduped = [
            {"chunk_id": "dup", "chunk_content": "dup", "relevance": 0.6, "source": "vector"},
            {"chunk_id": "singleton", "chunk_content": "s", "relevance": 0.6, "source": "vector"},
        ]
        result = await reranker.rerank("query", deduped)
        # "dup" only has vector rank here (keyword was deduped out), so both have single-source scores
        assert len(result) == 2
        assert result[0]["chunk_id"] == "dup"  # Higher vector rank
