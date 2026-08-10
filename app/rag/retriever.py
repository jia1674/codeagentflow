from __future__ import annotations

import logging
import math
import re
from abc import ABC, abstractmethod

from sqlalchemy import desc, or_, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.rag_chunk import RagChunk
from app.rag.indexer import EmbeddingProvider, _build_embedding_provider

logger = logging.getLogger(__name__)

# ── Reranker abstraction ──


class RerankerProvider(ABC):
    """Abstract reranker — scores candidates by relevance to query."""

    @abstractmethod
    async def rerank(self, query: str, candidates: list[dict]) -> list[dict]:
        """Return candidates with updated relevance scores, sorted desc."""
        ...


class RRFReranker(RerankerProvider):
    """Reciprocal Rank Fusion — zero-cost, zero-latency rerank.

    Merges vector and keyword results by their ranked positions using the RRF formula:
        score(doc) = 1/(k + rank_vector) + 1/(k + rank_keyword)

    For candidates from a single source, the source rank is used directly.
    """

    def __init__(self, k: int = 60):
        self.k = k

    async def rerank(self, query: str, candidates: list[dict]) -> list[dict]:
        # Separate by source
        vector = [(i, c) for i, c in enumerate(candidates) if c.get("source") == "vector"]
        keyword = [(i, c) for i, c in enumerate(candidates) if c.get("source") == "keyword"]
        reranked = {c["chunk_id"]: c for c in candidates}  # base reference

        for idx, c in enumerate(candidates):
            score = 0.0
            cid = c["chunk_id"]
            # Vector rank contribution
            for rank, v in vector:
                if v["chunk_id"] == cid:
                    score += 1.0 / (self.k + rank + 1)
                    break
            # Keyword rank contribution
            for rank, kc in keyword:
                if kc["chunk_id"] == cid:
                    score += 1.0 / (self.k + rank + 1)
                    break
            # If neither source matched, keep original relevance
            if score == 0.0:
                score = c.get("relevance", 0.5)
            c["relevance"] = score
            c["source"] = c.get("source", "") + "+rrf"

        return sorted(candidates, key=lambda x: x.get("relevance", 0), reverse=True)


class CrossEncoderReranker(RerankerProvider):
    """BGE-reranker-v2-m3 cross-encoder — high quality, requires sentence-transformers.

    Lazily loaded. Install: pip install sentence-transformers
    """

    def __init__(self, model_name: str = "BAAI/bge-reranker-v2-m3"):
        self.model_name = model_name
        self._model = None

    def _load_model(self):
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(self.model_name)
        return self._model

    async def rerank(self, query: str, candidates: list[dict]) -> list[dict]:
        import asyncio

        if not candidates:
            return candidates

        model = self._load_model()
        pairs = [(query, c["chunk_content"][:2000]) for c in candidates]
        scores = await asyncio.to_thread(model.predict, pairs, show_progress_bar=False)

        for c, score in zip(candidates, scores):
            c["relevance"] = float(score)
            c["source"] = c.get("source", "") + "+cross-encoder"

        return sorted(candidates, key=lambda x: x.get("relevance", 0), reverse=True)


def _build_reranker(llm_manager=None) -> RerankerProvider:
    """Factory: RAG_RERANKER → reranker instance."""
    s = get_settings()
    reranker_name = s.rag.reranker

    if reranker_name == "rrf":
        return RRFReranker()

    if reranker_name == "cross-encoder":
        return CrossEncoderReranker()

    if reranker_name == "llm" and llm_manager:
        return LLMReranker(llm_manager)

    logger.info(f"Unknown reranker '{reranker_name}', falling back to RRF")
    return RRFReranker()


class LLMReranker(RerankerProvider):
    """LLM listwise rerank — one API call to rank all candidates at once."""

    def __init__(self, llm_manager):
        self.llm = llm_manager

    async def rerank(self, query: str, candidates: list[dict]) -> list[dict]:
        if not candidates or not self.llm:
            return candidates

        try:
            items = "\n\n".join(
                f"[{i}] {c['chunk_content'][:800]}" for i, c in enumerate(candidates)
            )
            prompt = (
                f"查询: {query}\n\n"
                f"候选代码片段:\n{items}\n\n"
                "请按与查询的相关度从高到低排序，只返回索引数字列表，如: 2, 0, 3, 1"
            )
            content, _ = await self.llm.chat(
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=32,
            )
            # Parse ranking
            ranks = [int(x.strip()) for x in content.split(",") if x.strip().isdigit()]
            for rank_idx, cand_idx in enumerate(ranks):
                if 0 <= cand_idx < len(candidates):
                    candidates[cand_idx]["relevance"] = 1.0 - (rank_idx / max(1, len(candidates)))
                    candidates[cand_idx]["source"] = candidates[cand_idx].get("source", "") + "+llm-rerank"
        except Exception:
            logger.warning("RAG LLM re-rank parse failed, using raw candidates", exc_info=True)

        return sorted(candidates, key=lambda x: x.get("relevance", 0), reverse=True)


# ── Retriever ──


class RAGRetriever:
    """Multi-path retrieval: vector similarity + keyword, topped by configurable reranker."""

    def __init__(self, llm_manager=None, embedding_provider: EmbeddingProvider | None = None):
        self.settings = get_settings()
        self.top_k: int = self.settings.rag.top_k
        self.rerank_threshold: float = self.settings.rag.llm_rerank_threshold
        self.llm = llm_manager
        self.embedder = embedding_provider or _build_embedding_provider()
        self.reranker = _build_reranker(llm_manager)

    async def search(
        self,
        query: str,
        db: AsyncSession,
        top_k: int | None = None,
        rerank: bool = True,
        code_type: str | None = None,
    ) -> list[dict]:
        k = top_k or self.top_k

        # Phase 0: query expansion for cross-language retrieval
        expanded_query = query
        if self.settings.rag.query_expand and self.llm:
            expanded = await self._expand_query(query)
            if expanded:
                expanded_query = f"{query} {expanded}"

        # Phase 1: vector similarity (cosine via PGVector <=> operator)
        vector_results = await self._vector_search(expanded_query, db, k * 2, code_type=code_type)

        # Phase 2: keyword full-text search with TF-IDF scoring
        keyword_results = await self._keyword_search(expanded_query, db, k, code_type=code_type)

        # Merge + dedup
        merged = self._merge_results(vector_results, keyword_results, k * 2)

        # Phase 3: rerank via pluggable reranker
        if rerank and merged:
            merged = await self.reranker.rerank(expanded_query, merged)

        # Threshold filter
        final = [c for c in merged if c.get("relevance", 1.0) >= self.rerank_threshold]
        return final[:k]

    async def _vector_search(self, query: str, db: AsyncSession, limit: int, code_type: str | None = None) -> list[dict]:
        try:
            query_vec = (await self.embedder.embed([query]))[0]
            vec_str = "[" + ",".join(f"{v:.8f}" for v in query_vec) + "]"

            where_clause = ""
            params = {"vec": vec_str, "limit": limit}
            if code_type:
                where_clause = "WHERE code_type = :code_type "
                params["code_type"] = code_type

            stmt = (
                text(
                    "SELECT chunk_id, source_file, chunk_content, code_type, func_name, "
                    "1 - (embedding <=> :vec) AS similarity "
                    "FROM rag_chunks "
                    + where_clause
                    + "ORDER BY embedding <=> :vec "
                    "LIMIT :limit"
                )
                .bindparams(**params)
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

    async def _keyword_search(self, query: str, db: AsyncSession, limit: int, code_type: str | None = None) -> list[dict]:
        try:
            keywords = [w.strip().lower() for w in query.split() if len(w.strip()) > 2]
            if not keywords:
                return []

            conditions = [
                RagChunk.chunk_content.ilike(f"%{kw}%") for kw in keywords[:8]
            ]
            if code_type:
                conditions.append(RagChunk.code_type == code_type)

            stmt = (
                select(RagChunk)
                .where(or_(*conditions))
                .order_by(desc(RagChunk.updated_at))
                .limit(limit)
            )
            result = await db.execute(stmt)
            rows = result.scalars().all()

            # Compute TF-IDF relevance per chunk instead of fixed 0.5
            scored = []
            for r in rows:
                content_lower = r.chunk_content.lower()
                total_words = max(1, len(content_lower.split()))
                keyword_hits = sum(content_lower.count(kw) for kw in keywords)
                # TF component normalized by doc length
                tf = keyword_hits / total_words
                # IDF component: rare keywords contribute more
                idf_sum = 0.0
                for kw in keywords:
                    if kw in content_lower:
                        idf_sum += math.log((limit + 1) / (1 + 1))  # simplified IDF
                # Combine and normalize to [0, 1]
                score = min(1.0, (tf * 20 + idf_sum * 0.1))
                scored.append({
                    "chunk_id": r.chunk_id,
                    "source_file": r.source_file,
                    "chunk_content": r.chunk_content,
                    "code_type": r.code_type,
                    "func_name": r.func_name,
                    "relevance": round(score, 4),
                    "source": "keyword",
                })

            scored.sort(key=lambda x: x["relevance"], reverse=True)
            return scored
        except Exception as exc:
            logger.debug(f"Keyword search skipped: {exc}")
            return []

    async def _expand_query(self, query: str) -> str:
        """Expand Chinese query with English technical synonyms for cross-language retrieval.

        Uses a lightweight LLM call (temperature=0, max_tokens=60).
        Returns empty string on failure so the caller falls back to the original query.
        """
        try:
            prompt = (
                "将以下查询扩展为适合代码搜索的关键词列表。"
                "输出中英文技术术语、同义词、相关API名称，用空格分隔。只输出关键词，不要解释。\n\n"
                f"查询: {query}"
            )
            content, _ = await self.llm.chat(
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=60,
            )
            expanded = content.strip()
            if expanded and expanded != query:
                logger.debug(f"Query expanded: '{query}' → '{expanded[:120]}'")
                return expanded
            return ""
        except Exception:
            logger.warning("RAG query expansion failed, using original query", exc_info=True)
            return ""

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

    async def error_retrieval(self, error_message: str, db: AsyncSession) -> list[dict]:
        """Secondary RAG triggered by sandbox errors — find related fix chunks."""
        return await self.search(f"错误 异常 修复 解决方法 {error_message}", db, top_k=3, rerank=True)
