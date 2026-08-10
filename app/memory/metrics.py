from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.pipeline_episode import PipelineEpisode
from app.models.semantic_memory import SemanticMemory

logger = logging.getLogger(__name__)


class MemoryMetrics:
    """Observability dashboard for the memory system.

    All methods degrade gracefully when the database is unreachable.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession] | None = None):
        self._session_factory = session_factory
        self._db_ok = True

    async def _db(self):
        if not self._session_factory or not self._db_ok:
            return None
        try:
            return self._session_factory()
        except Exception:
            self._db_ok = False
            logger.warning("MemoryMetrics: database unavailable, operating in degraded mode")
            return None

    async def snapshot(self) -> dict:
        db_ctx = await self._db()
        if db_ctx is None:
            return {"status": "no_db"}

        try:
            async with db_ctx as db:
                return {
                    "episodes": await self._episode_stats(db),
                    "semantic": await self._semantic_stats(db),
                    "taken_at": datetime.now(timezone.utc).isoformat(),
                }
        except Exception:
            self._db_ok = False
            logger.warning("MemoryMetrics: snapshot query failed", exc_info=True)
            return {"status": "db_error"}

    @staticmethod
    async def _episode_stats(db: AsyncSession) -> dict:
        total = await db.scalar(select(func.count(PipelineEpisode.episode_id)))
        delivered = await db.scalar(
            select(func.count(PipelineEpisode.episode_id)).where(
                PipelineEpisode.delivered == True
            )
        )
        failed = await db.scalar(
            select(func.count(PipelineEpisode.episode_id)).where(
                PipelineEpisode.status == "failed"
            )
        )
        running = await db.scalar(
            select(func.count(PipelineEpisode.episode_id)).where(
                PipelineEpisode.status == "running"
            )
        )
        avg_quality = await db.scalar(
            select(func.avg(PipelineEpisode.quality_score)).where(
                PipelineEpisode.quality_score.isnot(None)
            )
        )
        avg_tokens = await db.scalar(
            select(func.avg(PipelineEpisode.total_tokens)).where(
                PipelineEpisode.total_tokens.isnot(None)
            )
        )
        avg_wall_ms = await db.scalar(
            select(func.avg(PipelineEpisode.wall_time_ms)).where(
                PipelineEpisode.wall_time_ms.isnot(None)
            )
        )
        return {
            "total": total or 0,
            "delivered": delivered or 0,
            "failed": failed or 0,
            "running": running or 0,
            "delivery_rate": round(delivered / total, 3) if total else 0,
            "avg_quality_score": round(float(avg_quality), 1) if avg_quality else None,
            "avg_tokens": int(avg_tokens) if avg_tokens else None,
            "avg_wall_time_ms": int(avg_wall_ms) if avg_wall_ms else None,
        }

    @staticmethod
    async def _semantic_stats(db: AsyncSession) -> dict:
        total = await db.scalar(select(func.count(SemanticMemory.memory_id)))
        by_type = {}
        for stype in ("code", "pattern", "error_fix", "architecture"):
            cnt = await db.scalar(
                select(func.count(SemanticMemory.memory_id)).where(
                    SemanticMemory.source_type == stype
                )
            )
            by_type[stype] = cnt or 0

        total_reuse = await db.scalar(
            select(func.sum(SemanticMemory.reuse_count))
        )
        avg_quality = await db.scalar(
            select(func.avg(SemanticMemory.quality_score)).where(
                SemanticMemory.quality_score.isnot(None)
            )
        )
        return {
            "total": total or 0,
            "by_source_type": by_type,
            "total_reuse_count": int(total_reuse) if total_reuse else 0,
            "avg_hit_rate": round((int(total_reuse) if total_reuse else 0) / max(total, 1), 2),
            "avg_quality_score": round(float(avg_quality), 1) if avg_quality else None,
        }
