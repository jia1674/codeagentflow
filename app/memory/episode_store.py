from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.memory._degradable import DegradableStore
from app.models.pipeline_episode import PipelineEpisode

logger = logging.getLogger(__name__)

# ── Lightweight text tokenization for semantic retrieval ──

# Match either runs of ASCII word chars, or individual CJK characters
_WORD_SPLIT = re.compile(r"[a-zA-Z0-9_]+|[一-鿿]", re.UNICODE)


def _tokenize(text: str) -> set[str]:
    """Tokenize text into a set of lowercase word/character tokens."""
    return {t.lower() for t in _WORD_SPLIT.findall(text) if len(t) > 1 or ord(t[0]) > 0x4e00}


def _jaccard_similarity(a: set[str], b: set[str]) -> float:
    """Jaccard similarity between two token sets."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _tfidf_vector(tokens: set[str], idf: dict[str, float]) -> dict[str, float]:
    """Build a sparse TF-IDF vector for a token set."""
    vec: dict[str, float] = {}
    for t in tokens:
        vec[t] = 1.0 * idf.get(t, 1.0)  # TF=1 (binary) * IDF
    return vec


def _cosine_similarity(a: dict[str, float], b: dict[str, float]) -> float:
    """Cosine similarity between two sparse vectors."""
    if not a or not b:
        return 0.0
    dot = sum(a.get(k, 0.0) * b.get(k, 0.0) for k in set(a) | set(b))
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _compute_idf(documents: list[set[str]]) -> dict[str, float]:
    """Compute inverse document frequency for a corpus."""
    n = len(documents)
    if n == 0:
        return {}
    df: dict[str, int] = {}
    for doc in documents:
        for term in doc:
            df[term] = df.get(term, 0) + 1
    return {term: math.log((n + 1) / (freq + 1)) + 1.0 for term, freq in df.items()}

# Keys that carry agent outputs or state-critical info — stored in stage_results.
# Keep in sync with GlobalState.model_fields when adding/removing state fields.
_PERSIST_KEYS = {
    "planning_output", "code_dev_output", "code_dev_output_prev",
    "unit_test_output", "test_results", "static_scan_output",
    "code_review_output", "doc_gen_output", "delivery_self_check", "package_manifest",
    "package_verification", "package_zip_path",
    "arbitration_report", "agent_confidences", "node_timings",
    "current_stage", "completed", "quality_score", "package_version",
    "fix_count", "correction_active", "correction_history",
    "correction_instruction", "correction_snapshot", "correction_confirmed",
    "fix_scope", "correction_input", "error", "error_info",
}


class EpisodeStore(DegradableStore):
    """L2 Episodic Memory — persisted pipeline run records with full process state.

    All methods degrade gracefully when the database is unreachable
    via the inherited :class:`DegradableStore` retry-with-cooldown pattern.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession] | None = None):
        super().__init__(session_factory)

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
            logger.warning("EpisodeStore: get_episode failed", exc_info=True)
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
            logger.warning("EpisodeStore: get_latest failed", exc_info=True)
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
            logger.warning("EpisodeStore: list_episodes failed", exc_info=True)
            return []

    # ── Semantic retrieval (P2-16) ──

    async def find_similar(
        self,
        requirement: str,
        top_k: int = 5,
        min_similarity: float = 0.15,
        status_filter: str | None = "completed",
    ) -> list[dict[str, Any]]:
        """Find historically similar episodes using TF-IDF + cosine similarity.

        Searches completed episodes (by default) whose requirements are
        semantically similar to the given ``requirement`` text.  Results
        include a ``similarity`` score (0–1) and a ``matched_patterns``
        summary of what succeeded in the similar run.

        This enables "终身记忆" — the planner can inject patterns from
        similar past tasks to improve first-attempt quality.

        Args:
            requirement: The new task requirement text.
            top_k: Maximum number of results.
            min_similarity: Minimum similarity threshold (0–1).
            status_filter: Only consider episodes with this status (None = all).

        Returns:
            List of dicts with ``episode_id``, ``task_id``, ``requirement``,
            ``similarity``, ``quality_score``, ``agent_confidences``,
            and ``matched_patterns``.
        """
        # Fetch candidates from DB
        episodes = await self.list_episodes(
            status=status_filter,
            limit=100,  # reasonable corpus size for local TF-IDF
        )
        if not episodes:
            return []

        # Build corpus: episode requirements that are non-empty
        corpus: list[tuple[PipelineEpisode, set[str]]] = []
        for ep in episodes:
            req = (ep.requirement or "").strip()
            if req:
                corpus.append((ep, _tokenize(req)))

        if not corpus:
            return []

        # Compute IDF over the corpus
        idf = _compute_idf([tokens for _, tokens in corpus])

        # Query vector
        query_tokens = _tokenize(requirement)
        if not query_tokens:
            return []

        query_vec = _tfidf_vector(query_tokens, idf)

        # Score each candidate
        scored: list[tuple[float, PipelineEpisode]] = []
        for ep, tokens in corpus:
            doc_vec = _tfidf_vector(tokens, idf)
            sim = _cosine_similarity(query_vec, doc_vec)
            if sim >= min_similarity:
                scored.append((sim, ep))

        # Sort descending by similarity
        scored.sort(key=lambda x: x[0], reverse=True)

        # Build results
        results: list[dict[str, Any]] = []
        for sim, ep in scored[:top_k]:
            # Extract successful patterns from stage_results
            patterns: list[str] = []
            sr = ep.stage_results or {}
            for node_name in ("planning", "code_dev", "unit_test"):
                node_data = sr.get(node_name, {})
                if isinstance(node_data, dict):
                    confidence = node_data.get("agent_confidences", {}).get(
                        node_name.replace("_node", "_agent"), 0
                    )
                    if isinstance(confidence, (int, float)) and confidence > 0.7:
                        patterns.append(f"{node_name} 置信度 {confidence:.0%}")

            results.append({
                "episode_id": ep.episode_id,
                "task_id": ep.task_id,
                "requirement": (ep.requirement or "")[:500],
                "similarity": round(sim, 4),
                "quality_score": ep.quality_score or 0,
                "agent_confidences": ep.agent_confidence_scores or {},
                "matched_patterns": patterns,
            })

        return results

    async def get_successful_patterns(
        self,
        requirement: str,
        top_k: int = 3,
    ) -> str:
        """Return a human-readable summary of patterns from similar past tasks.

        Intended to be injected into the planning prompt as "历史经验".
        Returns an empty string if no similar tasks are found.
        """
        similars = await self.find_similar(requirement, top_k=top_k, min_similarity=0.12)
        if not similars:
            return ""

        lines = ["## 历史经验（来自相似任务）\n"]
        for i, s in enumerate(similars, 1):
            lines.append(
                f"{i}. 任务 `{s['task_id'][:12]}...` "
                f"(相似度 {s['similarity']:.0%}, 质量 {s['quality_score']})"
            )
            if s["matched_patterns"]:
                lines.append(f"   成功模式: {', '.join(s['matched_patterns'])}")
        return "\n".join(lines)

    @staticmethod
    def _build_state_dict(episode: PipelineEpisode) -> dict:
        """Shared logic for to_state_dict / to_state_dict_sync — extracts state from episode."""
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
        pipeline_order = [
            "planning", "code_dev", "unit_test", "static_scan",
            "code_review", "arbitration", "correction", "doc_package",
        ]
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
            "package_manifest": doc_package.get("package_manifest"),
            "package_verification": doc_package.get("package_verification"),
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

    def to_state_dict(self, episode: PipelineEpisode) -> dict:
        """Reconstruct a GlobalState-compatible dict from episode + stage_results.  Synchronous — no I/O."""
        return self._build_state_dict(episode)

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
        """Synchronous version of to_state_dict() — delegates to shared logic."""
        return EpisodeStore._build_state_dict(episode)
