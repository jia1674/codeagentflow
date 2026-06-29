from __future__ import annotations

import logging

from sqlalchemy import desc, func, or_, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.rag_chunk import RagChunk
from app.rag.indexer import HashEmbeddingProvider

logger = logging.getLogger(__name__)


class RAGRetriever:
    """Multi-path retrieval: vector similarity + keyword, topped by LLM rerank."""

    def __init__(self, llm_manager=None):
        self.settings = get_settings()
        self.top_k: int = self.settings.rag.top_k  # 4
        self.rerank_threshold: float = self.settings.rag.llm_rerank_threshold  # 0.3
        self.llm = llm_manager
        self._hash_embedder = HashEmbeddingProvider()

    async def search(
        self,
        query: str,
        db: AsyncSession,
        top_k: int | None = None,
        rerank: bool = True,
    ) -> list[dict]:
        k = top_k or self.top_k

        # Phase 1: vector similarity (cosine via PGVector <=> operator)
        vector_results = await self._vector_search(query, db, k * 2)

        # Phase 2: keyword full-text search
        keyword_results = await self._keyword_search(query, db, k)

        # Merge + dedup
        merged = self._merge_results(vector_results, keyword_results, k * 2)

        # Phase 3: LLM rerank
        if rerank and self.llm and merged:
            merged = await self._llm_rerank(query, merged)

        # Threshold filter
        final = [c for c in merged if c.get("relevance", 1.0) >= self.rerank_threshold]
        return final[:k]

    async def _vector_search(self, query: str, db: AsyncSession, limit: int) -> list[dict]:
        try:
            query_vec = (await self._hash_embedder.embed([query]))[0]
            vec_str = "[" + ",".join(f"{v:.8f}" for v in query_vec) + "]"
            stmt = (
                text(
                    "SELECT chunk_id, source_file, chunk_content, code_type, func_name, "
                    "1 - (embedding <=> :vec) AS similarity "
                    "FROM rag_chunks "
                    "ORDER BY embedding <=> :vec "
                    "LIMIT :limit"
                )
                .bindparams(vec=vec_str, limit=limit)
                .columns()
            )
            result = await db.execute(stmt)
            return [
                {
                    "chunk_id": row.chunk_id,
                    "source_file": row.source_file,
                    "chunk_content": row.chunk_content,
                    "code_type": row.code_type,
                    "func_name": row.func_name,
                    "relevance": max(0.0, float(row.similarity or 0)),
                    "source": "vector",
                }
                for row in result.fetchall()
            ]
        except Exception as exc:
            logger.debug(f"Vector search skipped: {exc}")
            return []

    async def _keyword_search(self, query: str, db: AsyncSession, limit: int) -> list[dict]:
        try:
            # Simple LIKE-based keyword matching
            keywords = [w.strip() for w in query.split() if len(w.strip()) > 2]
            if not keywords:
                return []

            conditions = [
                RagChunk.chunk_content.ilike(f"%{kw}%") for kw in keywords[:5]
            ]
            stmt = (
                select(RagChunk)
                .where(or_(*conditions))
                .order_by(desc(RagChunk.updated_at))
                .limit(limit)
            )
            result = await db.execute(stmt)
            rows = result.scalars().all()
            return [
                {
                    "chunk_id": r.chunk_id,
                    "source_file": r.source_file,
                    "chunk_content": r.chunk_content,
                    "code_type": r.code_type,
                    "func_name": r.func_name,
                    "relevance": 0.5,
                    "source": "keyword",
                }
                for r in rows
            ]
        except Exception as exc:
            logger.debug(f"Keyword search skipped: {exc}")
            return []

    def _merge_results(self, vector: list[dict], keyword: list[dict], limit: int) -> list[dict]:
        seen: set[str] = set()
        merged: list[dict] = []
        for r in sorted(vector, key=lambda x: x.get("relevance", 0), reverse=True):
            cid = r["chunk_id"]
            if cid not in seen:
                seen.add(cid)
                merged.append(r)
        for r in keyword:
            cid = r["chunk_id"]
            if cid not in seen:
                seen.add(cid)
                merged.append(r)
        return merged[:limit]

    async def _llm_rerank(self, query: str, candidates: list[dict]) -> list[dict]:
        """Use LLM to score relevance of each chunk to the query."""
        if not self.llm:
            return candidates

        for chunk in candidates:
            try:
                prompt = (
                    f"查询: {query}\n"
                    f"代码片段: {chunk['chunk_content'][:1200]}\n"
                    "请仅回复一个 0-1 之间的数字，表示该片段与查询的相关程度。"
                )
                content, _ = await self.llm.chat(
                    messages=[{"role": "user", "content": prompt}],
                    provider="openai",
                    temperature=0,
                    max_tokens=4,
                )
                score = float(content.strip()) if content and content.strip().replace(".", "").isdigit() else 0.5
                chunk["relevance"] = min(1.0, max(0.0, score))
                chunk["source"] = chunk.get("source", "") + "+rerank"
            except Exception:
                pass

        return sorted(candidates, key=lambda x: x.get("relevance", 0), reverse=True)

    async def error_retrieval(self, error_message: str, db: AsyncSession) -> list[dict]:
        """Secondary RAG triggered by sandbox errors — find related fix chunks."""
        return await self.search(f"错误 异常 修复 解决方法 {error_message}", db, top_k=3, rerank=True)
