from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone

from sqlalchemy import desc, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.memory._degradable import DegradableStore
from app.models.semantic_memory import SemanticMemory

logger = logging.getLogger(__name__)

SOURCE_TYPES = ("code", "pattern", "error_fix", "architecture")


class SemanticStore(DegradableStore):
    """L3 Semantic Memory — cross-task knowledge extracted & indexed from episodes.

    All methods degrade gracefully when the database is unreachable
    via the inherited :class:`DegradableStore` retry-with-cooldown pattern.
    Embeddings are generated via the same provider configured for RAG.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession] | None = None):
        super().__init__(session_factory)
        self._episode_store = None
        self._embedder = None  # lazy-loaded

    @property
    def embedder(self):
        if self._embedder is None:
            try:
                from app.rag.indexer import _build_embedding_provider
                self._embedder = _build_embedding_provider()
            except Exception:
                logger.warning("SemanticStore: embedding provider unavailable, using metadata-only search")
                self._embedder = False  # sentinel: tried and failed
        return self._embedder if self._embedder is not False else None

    async def close(self):
        """Close the embedding provider's HTTP client (if any)."""
        if self._embedder is not None and self._embedder is not False:
            if hasattr(self._embedder, "close"):
                try:
                    await self._embedder.close()
                except Exception:
                    logger.warning("SemanticStore: failed to close embedding provider", exc_info=True)

    @property
    def episode_store(self):
        if self._episode_store is None:
            from app.memory.episode_store import EpisodeStore
            self._episode_store = EpisodeStore(self._session_factory)
        return self._episode_store

    async def extract_from_episode(self, episode_id: str):
        episode = await self.episode_store.get_episode(episode_id)
        if episode is None:
            return

        if not episode.delivered or (episode.quality_score or 0) < get_settings().rag.index_quality_threshold:
            return

        memories = []

        # Pattern: requirement -> sub_task decomposition structure
        stage = (episode.stage_results or {}).get("planning", {})
        if stage and episode.requirement:
            memories.append({
                "source_type": "pattern",
                "content": f"需求: {episode.requirement[:500]}\n规划结果: {str(stage)[:500]}",
                "content_type": "doc",
                "quality_score": episode.quality_score,
                "task_keywords": self._extract_keywords(episode.requirement or ""),
            })

        # Error_fix: from correction_history
        for cr in (episode.correction_history or [])[:3]:
            inp = cr.get("input_text", "")
            diff = cr.get("diff_summary", "")
            if inp or diff:
                keywords = self._extract_keywords(inp)
                memories.append({
                    "source_type": "error_fix",
                    "content": f"错误/修正需求: {inp}\n效果: {diff}",
                    "content_type": "doc",
                    "quality_score": episode.quality_score,
                    "task_keywords": keywords,
                })

        # Architecture: from planning
        stage_plan = (episode.stage_results or {}).get("planning", {})
        if isinstance(stage_plan, dict):
            arch_notes = stage_plan.get("architecture_notes", "")
            if arch_notes:
                keywords = self._extract_keywords(str(arch_notes))
                memories.append({
                    "source_type": "architecture",
                    "content": str(arch_notes)[:800],
                    "content_type": "doc",
                    "quality_score": episode.quality_score,
                    "task_keywords": keywords,
                })

        if memories:
            await self.index_memories(episode_id, memories, episode.project_id)

    async def index_memories(self, episode_id: str, memories: list[dict], project_id: str | None = None):
        db_ctx = await self._db()
        if db_ctx is None:
            return

        # Generate embeddings for new memories
        texts = [m["content"] for m in memories]
        embeddings: list[list[float]] | None = None
        emb = self.embedder
        if emb is not None:
            try:
                embeddings = await emb.embed(texts)
            except Exception:
                logger.warning("SemanticStore: embedding generation failed, storing without vectors")

        try:
            async with db_ctx as db:
                count = 0
                for i, m in enumerate(memories):
                    mid = hashlib.sha256(m["content"].encode()).hexdigest()[:24]

                    existing = await db.get(SemanticMemory, mid)
                    if existing:
                        existing.reuse_count = (existing.reuse_count or 0) + 1
                        count += 1
                        continue

                    sm = SemanticMemory(
                        memory_id=mid,
                        source_episode_id=episode_id,
                        project_id=project_id,
                        source_type=m["source_type"],
                        content_type=m.get("content_type"),
                        content=m["content"],
                        embedding=embeddings[i] if embeddings else None,
                        task_keywords=m.get("task_keywords"),
                        success=True,
                        quality_score=m.get("quality_score"),
                    )
                    db.add(sm)
                    count += 1

                await db.commit()
            logger.info(f"SemanticStore: indexed {count} memories from episode {episode_id}")
        except Exception:
            self._db_ok = False
            logger.warning("SemanticStore: index_memories failed", exc_info=True)

    async def search(
        self,
        query: str,
        source_type: str | None = None,
        project_id: str | None = None,
        top_k: int = 4,
        quality_min: int = 50,
    ) -> list[dict]:
        db_ctx = await self._db()
        if db_ctx is None:
            return []
        try:
            async with db_ctx as db:
                conditions = [
                    SemanticMemory.success == True,
                    SemanticMemory.quality_score >= quality_min,
                ]
                if source_type:
                    conditions.append(SemanticMemory.source_type == source_type)
                if project_id:
                    conditions.append(SemanticMemory.project_id == project_id)

                # Try vector similarity search if embeddings are available
                query_vec = None
                emb = self.embedder
                if emb is not None:
                    try:
                        vecs = await emb.embed([query])
                        query_vec = vecs[0] if vecs else None
                    except Exception:
                        logger.warning("SemanticStore: query embedding failed, falling back to metadata search")

                if query_vec is not None:
                    # pgvector cosine distance: <=> returns distance, 1-distance = similarity
                    try:
                        from pgvector.sqlalchemy import Vector
                        distance = SemanticMemory.embedding.cosine_distance(query_vec)
                        stmt = (
                            select(SemanticMemory, distance.label("similarity"))
                            .where(SemanticMemory.embedding.isnot(None), *conditions)
                            .order_by(distance)
                            .limit(top_k)
                        )
                        result = await db.execute(stmt)
                        rows = result.all()
                        if rows:
                            results = []
                            for r, sim in rows:
                                r.reuse_count = (r.reuse_count or 0) + 1
                                results.append({
                                    "memory_id": r.memory_id,
                                    "source_type": r.source_type,
                                    "content": r.content,
                                    "quality_score": r.quality_score,
                                    "reuse_count": r.reuse_count,
                                    "project_id": r.project_id,
                                    "similarity": round(float(1.0 - sim), 4) if sim is not None else 0,
                                })
                            await db.commit()
                            return results
                    except Exception:
                        logger.warning("SemanticStore: vector search failed, falling back to metadata search", exc_info=True)

                # Fallback: metadata-only search ordered by reuse_count
                stmt = (
                    select(SemanticMemory)
                    .where(*conditions)
                    .order_by(desc(SemanticMemory.reuse_count), desc(SemanticMemory.created_at))
                    .limit(top_k)
                )
                result = await db.execute(stmt)
                rows = result.scalars().all()

                for r in rows:
                    r.reuse_count = (r.reuse_count or 0) + 1
                await db.commit()

                return [
                    {
                        "memory_id": r.memory_id,
                        "source_type": r.source_type,
                        "content": r.content,
                        "quality_score": r.quality_score,
                        "reuse_count": r.reuse_count,
                        "project_id": r.project_id,
                        "similarity": 0.0,
                    }
                    for r in rows
                ]
        except Exception:
            self._db_ok = False
            return []

    async def evict_low_value(self, min_reuse: int = 1, max_age_days: int = 30):
        db_ctx = await self._db()
        if db_ctx is None:
            return 0
        try:
            cutoff = datetime.now(timezone.utc).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            if max_age_days > 0:
                from datetime import timedelta
                cutoff = cutoff - timedelta(days=max_age_days)

            async with db_ctx as db:
                stmt = (
                    select(SemanticMemory)
                    .where(
                        SemanticMemory.reuse_count <= min_reuse,
                        SemanticMemory.created_at < cutoff,
                    )
                    .limit(100)
                )
                result = await db.execute(stmt)
                stale = list(result.scalars().all())
                count = len(stale)
                for s in stale:
                    await db.delete(s)
                if count:
                    await db.commit()
                    logger.info(f"SemanticStore: evicted {count} stale memories")
                return count
        except Exception:
            self._db_ok = False
            return 0

    @staticmethod
    def _extract_keywords(text: str) -> list[str]:
        import re
        words = re.findall(r"[一-鿿]{2,}|[a-zA-Z_]{3,}", text)
        return list(dict.fromkeys(words))[:10]
