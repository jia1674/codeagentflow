from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.pipeline_episode import PipelineEpisode

logger = logging.getLogger(__name__)

# Keys that carry agent outputs or state-critical info — stored in stage_results
_PERSIST_KEYS = {
    "planning_output", "code_dev_output", "code_dev_output_prev",
    "unit_test_output", "test_results", "static_scan_output",
    "code_review_output", "doc_gen_output", "delivery_self_check", "package_zip_path",
    "arbitration_report", "agent_confidences", "node_timings",
    "current_stage", "completed", "quality_score", "package_version",
    "fix_count", "correction_active", "correction_history",
    "correction_instruction", "correction_snapshot", "correction_confirmed",
    "fix_scope", "correction_input", "error", "error_info",
}


class EpisodeStore:
    """L2 Episodic Memory — persisted pipeline run records with full process state.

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
            logger.warning("EpisodeStore: database unavailable, operating in degraded mode")
            return None

    async def create(self, task_id: str, requirement: str, **kwargs) -> PipelineEpisode:
        episode = PipelineEpisode(
            task_id=task_id,
            requirement=requirement,
            version=kwargs.get("version", 1),
            parent_episode_id=kwargs.get("parent_episode_id"),
            project_id=kwargs.get("project_id"),
            mock_mode=kwargs.get("mock_mode", "off"),
            config_snapshot=kwargs.get("config_snapshot"),
            context_before=kwargs.get("context_before"),
            status="running",
        )
        db_ctx = await self._db()
        if db_ctx is None:
            return episode
        try:
            async with db_ctx as db:
                db.add(episode)
                await db.commit()
        except Exception:
            self._db_ok = False
            logger.warning("EpisodeStore: create failed, DB unavailable")
        return episode

    async def update_stage(self, episode_id: str, node_name: str, result: dict):
        db_ctx = await self._db()
        if db_ctx is None:
            return
        try:
            async with db_ctx as db:
                ep = await db.get(PipelineEpisode, episode_id)
                if ep is None:
                    return
                sr = dict(ep.stage_results or {})
                # Persist all agent-output keys for full state recovery
                sr[node_name] = {k: v for k, v in result.items() if k in _PERSIST_KEYS}
                ep.stage_results = sr
                await db.commit()
        except Exception:
            self._db_ok = False
            logger.warning("EpisodeStore: update_stage failed", exc_info=True)

    async def mark_delivered(
        self,
        episode_id: str,
        quality_score: int,
        package_version: int,
        context_after: dict | None = None,
        total_tokens: int = 0,
        wall_time_ms: int = 0,
        rag_chunks_used: list[str] | None = None,
        agent_confidences: dict | None = None,
    ):
        db_ctx = await self._db()
        if db_ctx is None:
            return
        try:
            async with db_ctx as db:
                ep = await db.get(PipelineEpisode, episode_id)
                if ep is None:
                    return
                ep.status = "completed"
                ep.delivered = True
                ep.quality_score = quality_score
                ep.package_version = package_version
                ep.context_after = context_after
                ep.total_tokens = total_tokens
                ep.wall_time_ms = wall_time_ms
                ep.rag_chunks_used = rag_chunks_used
                if agent_confidences:
                    ep.agent_confidence_scores = agent_confidences
                ep.completed_at = datetime.now(timezone.utc)
                await db.commit()
        except Exception:
            self._db_ok = False
            logger.warning("EpisodeStore: mark_delivered failed", exc_info=True)

    async def mark_failed(self, episode_id: str, error: str, error_info: dict | None = None):
        db_ctx = await self._db()
        if db_ctx is None:
            return
        try:
            async with db_ctx as db:
                ep = await db.get(PipelineEpisode, episode_id)
                if ep is None:
                    return
                ep.status = "failed"
                ep.error = error
                ep.error_info = error_info
                ep.completed_at = datetime.now(timezone.utc)
                await db.commit()
        except Exception:
            self._db_ok = False
            logger.warning("EpisodeStore: mark_failed failed", exc_info=True)

    async def record_correction(self, episode_id: str, correction_history: list, trust_score_deltas: dict):
        db_ctx = await self._db()
        if db_ctx is None:
            return
        try:
            async with db_ctx as db:
                ep = await db.get(PipelineEpisode, episode_id)
                if ep is None:
                    return
                ep.correction_history = correction_history
                ep.trust_score_deltas = trust_score_deltas
                await db.commit()
        except Exception:
            self._db_ok = False
            logger.warning("EpisodeStore: record_correction failed", exc_info=True)

    async def get_episode(self, episode_id: str) -> PipelineEpisode | None:
        db_ctx = await self._db()
        if db_ctx is None:
            return None
        try:
            async with db_ctx as db:
                return await db.get(PipelineEpisode, episode_id)
        except Exception:
            self._db_ok = False
            return None

    async def get_latest(self, task_id: str) -> PipelineEpisode | None:
        db_ctx = await self._db()
        if db_ctx is None:
            return None
        try:
            async with db_ctx as db:
                stmt = (
                    select(PipelineEpisode)
                    .where(PipelineEpisode.task_id == task_id)
                    .order_by(desc(PipelineEpisode.version))
                    .limit(1)
                )
                result = await db.execute(stmt)
                return result.scalar_one_or_none()
        except Exception:
            self._db_ok = False
            return None

    async def list_episodes(
        self,
        task_id: str | None = None,
        project_id: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[PipelineEpisode]:
        db_ctx = await self._db()
        if db_ctx is None:
            return []
        try:
            async with db_ctx as db:
                stmt = select(PipelineEpisode)
                if task_id:
                    stmt = stmt.where(PipelineEpisode.task_id == task_id)
                if project_id:
                    stmt = stmt.where(PipelineEpisode.project_id == project_id)
                if status:
                    stmt = stmt.where(PipelineEpisode.status == status)
                stmt = stmt.order_by(desc(PipelineEpisode.created_at)).limit(limit)
                result = await db.execute(stmt)
                return list(result.scalars().all())
        except Exception:
            self._db_ok = False
            return []

    async def to_state_dict(self, episode: PipelineEpisode) -> dict:
        """Reconstruct a GlobalState-compatible dict from episode + stage_results.

        Agent outputs are extracted from stage_results (keyed by node name).
        Cumulative fields (agent_confidences, node_timings) are merged across
        all nodes in pipeline order.
        """
        sr = episode.stage_results or {}

        # Extract individual node outputs
        planning = sr.get("planning", {})
        code_dev = sr.get("code_dev", {})
        unit_test = sr.get("unit_test", {})
        static_scan = sr.get("static_scan", {})
        code_review = sr.get("code_review", {})
        arbitration = sr.get("arbitration", {})
        correction = sr.get("correction", {})
        doc_package = sr.get("doc_package", {})

        # Merge agent_confidences across all nodes (later nodes override)
        confidences: dict[str, float] = {}
        for node in (planning, code_dev, unit_test, static_scan, code_review, doc_package):
            for k, v in (node.get("agent_confidences") or {}).items():
                confidences[k] = v

        # Merge node_timings across all nodes
        timings: dict[str, float] = {}
        for node in (planning, code_dev, unit_test, static_scan, code_review, arbitration, doc_package):
            for k, v in (node.get("node_timings") or {}).items():
                timings[k] = v

        # Determine current_stage from the furthest node that ran
        pipeline_order = ["planning", "code_dev", "unit_test", "static_scan", "code_review", "arbitration", "correction", "doc_package"]
        current_stage = "planning"
        for node_name in pipeline_order:
            if node_name in sr:
                current_stage = sr[node_name].get("current_stage", current_stage)

        # Lifecycle: did doc_package complete?
        completed = doc_package.get("completed", episode.delivered)

        # If episode has error/error_info at top level (mark_failed), use those
        error = episode.error
        error_info = episode.error_info

        state = {
            "task_id": episode.task_id,
            "requirement": episode.requirement or "",
            "mock_mode": episode.mock_mode or "off",

            # Agent outputs
            "planning_output": planning.get("planning_output"),
            "code_dev_output": code_dev.get("code_dev_output"),
            "code_dev_output_prev": code_dev.get("code_dev_output_prev"),
            "unit_test_output": unit_test.get("unit_test_output"),
            "test_results": unit_test.get("test_results"),
            "static_scan_output": static_scan.get("static_scan_output"),
            "code_review_output": code_review.get("code_review_output"),
            "doc_gen_output": doc_package.get("doc_gen_output"),
            "delivery_self_check": doc_package.get("delivery_self_check"),
            "package_zip_path": doc_package.get("package_zip_path"),
            "arbitration_report": arbitration.get("arbitration_report"),

            # Cumulative
            "agent_confidences": confidences,
            "node_timings": timings,

            # Lifecycle
            "current_stage": current_stage,
            "completed": completed,
            "error": error,
            "error_info": error_info,
            "quality_score": doc_package.get("quality_score", episode.quality_score or 0),
            "package_version": doc_package.get("package_version", episode.package_version or 1),
            "fix_count": arbitration.get("fix_count", 0),
            "token_usage": {"total": episode.total_tokens or 0},

            # Correction (from dedicated episode columns + correction node)
            "correction_history": episode.correction_history or [],
            "correction_active": correction.get("correction_active", False),
            "correction_input": correction.get("correction_input"),
            "correction_confirmed": correction.get("correction_confirmed", False),
            "correction_instruction": correction.get("correction_instruction"),
            "correction_snapshot": correction.get("correction_snapshot", {}),
            "fix_scope": correction.get("fix_scope", "full"),
        }
        return state

    # ── Synchronous helpers for testing ──

    def create_sync(self, task_id: str, requirement: str, **kwargs) -> PipelineEpisode:
        """Synchronous wrapper for create() — no DB needed, returns in-memory episode."""
        import uuid
        return PipelineEpisode(
            episode_id=kwargs.get("episode_id", uuid.uuid4().hex[:24]),
            task_id=task_id,
            requirement=requirement,
            version=kwargs.get("version", 1),
            parent_episode_id=kwargs.get("parent_episode_id"),
            project_id=kwargs.get("project_id"),
            mock_mode=kwargs.get("mock_mode", "off"),
            config_snapshot=kwargs.get("config_snapshot"),
            context_before=kwargs.get("context_before"),
            status=kwargs.get("status", "running"),
            delivered=kwargs.get("delivered", False),
        )

    @staticmethod
    def to_state_dict_sync(episode: PipelineEpisode) -> dict:
        """Synchronous version of to_state_dict()."""
        sr = episode.stage_results or {}

        planning = sr.get("planning", {})
        code_dev = sr.get("code_dev", {})
        unit_test = sr.get("unit_test", {})
        static_scan = sr.get("static_scan", {})
        code_review = sr.get("code_review", {})
        arbitration = sr.get("arbitration", {})
        correction = sr.get("correction", {})
        doc_package = sr.get("doc_package", {})

        confidences: dict[str, float] = {}
        for node in (planning, code_dev, unit_test, static_scan, code_review, doc_package):
            for k, v in (node.get("agent_confidences") or {}).items():
                confidences[k] = v

        timings: dict[str, float] = {}
        for node in (planning, code_dev, unit_test, static_scan, code_review, arbitration, doc_package):
            for k, v in (node.get("node_timings") or {}).items():
                timings[k] = v

        pipeline_order = ["planning", "code_dev", "unit_test", "static_scan", "code_review", "arbitration", "correction", "doc_package"]
        current_stage = "planning"
        for node_name in pipeline_order:
            if node_name in sr:
                current_stage = sr[node_name].get("current_stage", current_stage)

        completed = doc_package.get("completed", episode.delivered)
        error = episode.error
        error_info = episode.error_info

        return {
            "task_id": episode.task_id,
            "requirement": episode.requirement or "",
            "mock_mode": episode.mock_mode or "off",
            "planning_output": planning.get("planning_output"),
            "code_dev_output": code_dev.get("code_dev_output"),
            "code_dev_output_prev": code_dev.get("code_dev_output_prev"),
            "unit_test_output": unit_test.get("unit_test_output"),
            "test_results": unit_test.get("test_results"),
            "static_scan_output": static_scan.get("static_scan_output"),
            "code_review_output": code_review.get("code_review_output"),
            "doc_gen_output": doc_package.get("doc_gen_output"),
            "delivery_self_check": doc_package.get("delivery_self_check"),
            "package_zip_path": doc_package.get("package_zip_path"),
            "arbitration_report": arbitration.get("arbitration_report"),
            "agent_confidences": confidences,
            "node_timings": timings,
            "current_stage": current_stage,
            "completed": completed,
            "error": error,
            "error_info": error_info,
            "quality_score": doc_package.get("quality_score", episode.quality_score or 0),
            "package_version": doc_package.get("package_version", episode.package_version or 1),
            "fix_count": arbitration.get("fix_count", 0),
            "token_usage": {"total": episode.total_tokens or 0},
            "correction_history": episode.correction_history or [],
            "correction_active": correction.get("correction_active", False),
            "correction_input": correction.get("correction_input"),
            "correction_confirmed": correction.get("correction_confirmed", False),
            "correction_instruction": correction.get("correction_instruction"),
            "correction_snapshot": correction.get("correction_snapshot", {}),
            "fix_scope": correction.get("fix_scope", "full"),
        }
