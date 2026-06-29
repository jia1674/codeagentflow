from __future__ import annotations

import pytest

from app.rag.indexer import HashEmbeddingProvider


class TestHashEmbeddingProvider:
    @pytest.fixture
    def provider(self):
        return HashEmbeddingProvider()

    def test_dim(self, provider):
        assert provider.dim == 768

    @pytest.mark.asyncio
    async def test_single_embed(self, provider):
        vectors = await provider.embed(["hello"])
        assert len(vectors) == 1
        assert len(vectors[0]) == 768
        assert all(-1 <= v <= 1 for v in vectors[0])

    @pytest.mark.asyncio
    async def test_deterministic(self, provider):
        v1 = await provider.embed(["test text"])
        v2 = await provider.embed(["test text"])
        assert v1 == v2

    @pytest.mark.asyncio
    async def test_different_texts(self, provider):
        v1 = (await provider.embed(["hello"]))[0]
        v2 = (await provider.embed(["world"]))[0]
        assert v1 != v2

    @pytest.mark.asyncio
    async def test_batch(self, provider):
        vectors = await provider.embed(["a", "b", "c"])
        assert len(vectors) == 3
        assert all(len(v) == 768 for v in vectors)
