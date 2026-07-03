from __future__ import annotations

import json

import pytest

from app.rag.indexer import (
    EmbeddingProvider,
    HashEmbeddingProvider,
    OpenAIEmbeddingProvider,
)


class TestHashEmbeddingProvider:
    @pytest.fixture
    def provider(self):
        return HashEmbeddingProvider()

    def test_dim(self, provider):
        assert provider.dim == 1024

    @pytest.mark.asyncio
    async def test_single_embed(self, provider):
        vectors = await provider.embed(["hello"])
        assert len(vectors) == 1
        assert len(vectors[0]) == 1024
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
        assert all(len(v) == 1024 for v in vectors)


class TestOpenAIEmbeddingProvider:
    @pytest.fixture
    def mock_response(self):
        return {
            "data": [
                {"embedding": [0.1] * 1024, "index": 0},
                {"embedding": [0.2] * 1024, "index": 1},
            ]
        }

    def test_dim_default_1024(self):
        p = OpenAIEmbeddingProvider(api_key="sk-test")
        assert p.dim == 1024

    def test_custom_dim(self):
        p = OpenAIEmbeddingProvider(api_key="sk-test", dim=1536)
        assert p.dim == 1536

    @pytest.mark.asyncio
    async def test_embed_parses_response(self, mock_response):
        import httpx
        p = OpenAIEmbeddingProvider(api_key="sk-test", base_url="https://test.local/v1")
        class FakeTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                return httpx.Response(200, json=mock_response)
        p._client = httpx.AsyncClient(transport=FakeTransport(), base_url="https://test.local/v1")
        vectors = await p.embed(["text1", "text2"])
        assert len(vectors) == 2
        assert len(vectors[0]) == 1024
        assert vectors[0][0] == 0.1
        assert vectors[1][0] == 0.2
        await p.close()
