from __future__ import annotations

import hashlib
import logging
from abc import ABC, abstractmethod

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.rag_chunk import RagChunk

logger = logging.getLogger(__name__)


class EmbeddingProvider(ABC):
    """Abstract interface for embedding generation — swap in real models later."""

    @property
    @abstractmethod
    def dim(self) -> int:
        ...

    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        ...


class HashEmbeddingProvider(EmbeddingProvider):
    """Deterministic hash-based embedding — 768-dim, for MVP without CodeBERT.

    Produces a pseudo-embedding from SHA-256 hash of text. Stable across runs
    for the same input, so retrieval is reproducible. NOT semantic — real
    CodeBERT or text2vec provider replaces this in production.
    """

    @property
    def dim(self) -> int:
        return 768

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            h = hashlib.sha256(text.encode("utf-8")).digest()
            # Expand 32 bytes → 768 floats via repeated hashing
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


class RAGIndexer:
    """Chunk embedding + PGVector insertion."""

    def __init__(self, embedding_provider: EmbeddingProvider | None = None):
        self.embedder = embedding_provider or HashEmbeddingProvider()

    async def index_chunks(
        self,
        chunks: list[dict],
        db: AsyncSession,
    ) -> list[str]:
        chunk_ids: list[str] = []

        # Generate embeddings in batch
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
