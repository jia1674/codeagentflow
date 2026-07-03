from __future__ import annotations

import hashlib
import logging
from abc import ABC, abstractmethod

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.rag_chunk import RagChunk

logger = logging.getLogger(__name__)


class EmbeddingProvider(ABC):
    """Abstract interface for embedding generation — swap in real models via config."""

    @property
    @abstractmethod
    def dim(self) -> int:
        ...

    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        ...


class HashEmbeddingProvider(EmbeddingProvider):
    """Deterministic hash-based embedding — 1024-dim, for testing without API keys.

    Produces a pseudo-embedding from SHA-256 hash of text. Stable across runs
    for the same input, so retrieval is reproducible. NOT semantic — real
    CodeBERT or text2vec provider replaces this in production.
    """

    def __init__(self, dim: int = 1024):
        self._dim = dim

    @property
    def dim(self) -> int:
        return self._dim

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            h = hashlib.sha256(text.encode("utf-8")).digest()
            vals = []
            offset = 0
            while len(vals) < self.dim:
                h2 = hashlib.sha256(h + offset.to_bytes(4, "big")).digest()
                for b in h2:
                    vals.append((b / 255.0) * 2 - 1)  # [-1, 1]
                    if len(vals) >= self.dim:
                        break
                offset += 1
            vectors.append(vals[: self.dim])
        return vectors


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """OpenAI text-embedding-3-small / large — default production provider."""

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        api_key: str = "",
        base_url: str = "https://api.openai.com/v1",
        dim: int = 1024,
    ):
        self.model = model
        self._dim = dim
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(30),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )

    @property
    def dim(self) -> int:
        return self._dim

    async def embed(self, texts: list[str]) -> list[list[float]]:
        payload = {"input": texts, "model": self.model}
        if "text-embedding-3" in self.model:
            payload["dimensions"] = self.dim

        resp = await self._client.post("/embeddings", json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"OpenAI embedding API error {resp.status_code}: {resp.text[:500]}")

        data = resp.json()
        return [item["embedding"] for item in data["data"]]

    async def close(self):
        await self._client.aclose()


class LocalEmbeddingProvider(EmbeddingProvider):
    """Local sentence-transformers embedding — offline/air-gapped deployment.

    Uses BGE-M3 (1024-dim) by default. Requires: pip install sentence-transformers.
    Lazily loaded so the import only happens when this provider is selected.
    """

    def __init__(self, model_name: str = "BAAI/bge-m3", dim: int = 1024):
        self.model_name = model_name
        self._dim = dim
        self._model = None

    @property
    def dim(self) -> int:
        return self._dim

    def _load_model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name)
        return self._model

    async def embed(self, texts: list[str]) -> list[list[float]]:
        import asyncio

        model = self._load_model()
        embeddings = await asyncio.to_thread(
            model.encode, texts, normalize_embeddings=True, show_progress_bar=False
        )
        return embeddings.tolist()


def _build_embedding_provider() -> EmbeddingProvider:
    """Factory: RAG_EMBEDDING_PROVIDER → provider instance."""
    s = get_settings()
    provider_name = s.rag.embedding_provider
    dim = s.rag.embedding_dim
    model = s.rag.embedding_model

    if provider_name == "openai":
        api_key = s.openai_api_key or ""
        base_url = s.openai_base_url or "https://api.openai.com/v1"
        return OpenAIEmbeddingProvider(model=model, api_key=api_key, base_url=base_url, dim=dim)

    if provider_name == "dashscope":
        api_key = s.dashscope_api_key or ""
        base_url = s.dashscope_base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        return OpenAIEmbeddingProvider(model=model, api_key=api_key, base_url=base_url, dim=dim)

    if provider_name == "local":
        return LocalEmbeddingProvider(model_name=model, dim=dim)

    logger.info(f"Unknown embedding provider '{provider_name}', using hash fallback")
    return HashEmbeddingProvider(dim=dim)


class RAGIndexer:
    """Chunk embedding + PGVector insertion."""

    def __init__(self, embedding_provider: EmbeddingProvider | None = None):
        self.embedder = embedding_provider or _build_embedding_provider()

    async def index_chunks(
        self,
        chunks: list[dict],
        db: AsyncSession,
    ) -> list[str]:
        chunk_ids: list[str] = []

        texts = [c["chunk_content"] for c in chunks]
        embeddings = await self.embedder.embed(texts)

        for chunk_data, embedding in zip(chunks, embeddings):
            existing = await db.scalar(
                select(RagChunk).where(RagChunk.chunk_id == chunk_data["chunk_id"])
            )
            if existing:
                existing.chunk_content = chunk_data["chunk_content"]
                existing.source_file = chunk_data.get("source_file")
                existing.code_type = chunk_data.get("code_type")
                existing.func_name = chunk_data.get("func_name")
                existing.embedding = embedding
            else:
                rag_chunk = RagChunk(
                    chunk_id=chunk_data["chunk_id"],
                    source_file=chunk_data.get("source_file"),
                    chunk_content=chunk_data["chunk_content"],
                    code_type=chunk_data.get("code_type", "python"),
                    func_name=chunk_data.get("func_name", ""),
                    embedding=embedding,
                    context_long_id=chunk_data.get("context_long_id"),
                )
                db.add(rag_chunk)
            chunk_ids.append(chunk_data["chunk_id"])

        await db.flush()
        logger.info(f"Indexed {len(chunks)} chunks")
        return chunk_ids

    async def delete_chunks(self, chunk_ids: list[str], db: AsyncSession):
        for cid in chunk_ids:
            chunk = await db.scalar(select(RagChunk).where(RagChunk.chunk_id == cid))
            if chunk:
                await db.delete(chunk)
        await db.flush()
