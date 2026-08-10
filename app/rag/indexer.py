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


def _auto_detect_embedding_provider(dim: int, model: str) -> EmbeddingProvider:
    """Auto-detect available embedding provider in priority order.

    Priority: local (BGE-M3) → OpenAI → DashScope → hash (fallback)
    """
    s = get_settings()

    # 1. Try local sentence-transformers (BGE-M3, offline-capable)
    try:
        import sentence_transformers  # noqa: F401
        logger.info("Auto-detected local embedding provider (BGE-M3)")
        return LocalEmbeddingProvider(model_name=model or "BAAI/bge-m3", dim=dim)
    except ImportError:
        pass

    # 2. Try OpenAI if API key is set
    if s.openai_api_key:
        logger.info("Auto-detected OpenAI embedding provider")
        return OpenAIEmbeddingProvider(
            model=model or "text-embedding-3-small",
            api_key=s.openai_api_key,
            base_url=s.openai_base_url or "https://api.openai.com/v1",
            dim=dim,
        )

    # 3. Try DashScope (Tongyi) if API key is set
    if s.dashscope_api_key:
        logger.info("Auto-detected DashScope embedding provider")
        return OpenAIEmbeddingProvider(
            model=model or "text-embedding-v3",
            api_key=s.dashscope_api_key,
            base_url=s.dashscope_base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1",
            dim=dim,
        )

    # 4. Final fallback: deterministic hash (no API key needed, non-semantic)
    logger.warning(
        "No embedding provider available (no local model, no API keys). "
        "Falling back to hash-based embedding — retrieval will be non-semantic."
    )
    return HashEmbeddingProvider(dim=dim)


def _build_embedding_provider() -> EmbeddingProvider:
    """Factory: RAG_EMBEDDING_PROVIDER → provider instance."""
    s = get_settings()
    provider_name = s.rag.embedding_provider
    dim = s.rag.embedding_dim
    model = s.rag.embedding_model

    if provider_name == "auto":
        return _auto_detect_embedding_provider(dim, model)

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

    if provider_name == "hash":
        return HashEmbeddingProvider(dim=dim)

    logger.info(f"Unknown embedding provider '{provider_name}', using auto-detection fallback")
    return _auto_detect_embedding_provider(dim, model)


class RAGIndexer:
    """Chunk embedding + PGVector insertion.

    Uses a module-level shared embedding provider to avoid creating a new
    httpx.AsyncClient on every request.  Call ``close_shared_embedder()``
    at process shutdown.
    """

    _shared_embedder: EmbeddingProvider | None = None
    _shared_embedder_lock: "asyncio.Lock | None" = None

    def __init__(self, embedding_provider: EmbeddingProvider | None = None):
        self.embedder = embedding_provider or self._get_shared_embedder()
        self._owns_embedder = embedding_provider is not None  # only close if we didn't own it

    @classmethod
    def _get_shared_embedder(cls) -> EmbeddingProvider:
        if cls._shared_embedder is None:
            if cls._shared_embedder_lock is None:
                import asyncio
                cls._shared_embedder_lock = asyncio.Lock()
            # Lock-free fast path: 99% of calls hit the cached instance
            if cls._shared_embedder is None:
                cls._shared_embedder = _build_embedding_provider()
        return cls._shared_embedder

    @classmethod
    async def close_shared_embedder(cls):
        """Close the shared embedding provider's HTTP client (call at shutdown)."""
        if cls._shared_embedder is not None:
            if hasattr(cls._shared_embedder, "close"):
                await cls._shared_embedder.close()
            cls._shared_embedder = None


    async def index_chunks(
        self,
        chunks: list[dict],
        db: AsyncSession,
    ) -> list[str]:
        chunk_ids: list[str] = []

        texts = [c["chunk_content"] for c in chunks]
        embeddings = await self.embedder.embed(texts)

        # Batch-fetch all existing chunks to avoid N+1 per-chunk queries
        all_ids = [c["chunk_id"] for c in chunks]
        existing_map: dict[str, RagChunk] = {}
        if all_ids:
            result = await db.execute(
                select(RagChunk).where(RagChunk.chunk_id.in_(all_ids))
            )
            for row in result.scalars().all():
                existing_map[row.chunk_id] = row

        for chunk_data, embedding in zip(chunks, embeddings):
            cid = chunk_data["chunk_id"]
            existing = existing_map.get(cid)
            if existing:
                existing.chunk_content = chunk_data["chunk_content"]
                existing.source_file = chunk_data.get("source_file")
                existing.code_type = chunk_data.get("code_type")
                existing.func_name = chunk_data.get("func_name")
                existing.embedding = embedding
            else:
                rag_chunk = RagChunk(
                    chunk_id=cid,
                    source_file=chunk_data.get("source_file"),
                    chunk_content=chunk_data["chunk_content"],
                    code_type=chunk_data.get("code_type", "python"),
                    func_name=chunk_data.get("func_name", ""),
                    embedding=embedding,
                    context_long_id=chunk_data.get("context_long_id"),
                )
                db.add(rag_chunk)
            chunk_ids.append(cid)

        await db.flush()
        logger.info(f"Indexed {len(chunks)} chunks")
        return chunk_ids

    async def delete_chunks(self, chunk_ids: list[str], db: AsyncSession):
        if not chunk_ids:
            return
        # Batch-fetch existing chunks, then delete in bulk
        result = await db.execute(
            select(RagChunk).where(RagChunk.chunk_id.in_(chunk_ids))
        )
        for chunk in result.scalars().all():
            await db.delete(chunk)
        await db.flush()
