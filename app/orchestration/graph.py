from __future__ import annotations

import logging
import time
from typing import Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

try:
    from langgraph.checkpoint.postgres import PostgresSaver as _PostgresSaver
    _POSTGRES_SAVER_AVAILABLE = True
except ImportError:  # pragma: no cover — optional dependency
    _PostgresSaver = None
    _POSTGRES_SAVER_AVAILABLE = False

try:
    from langgraph.checkpoint.sqlite import SqliteSaver as _SqliteSaver
    _SQLITE_SAVER_AVAILABLE = True
except ImportError:  # pragma: no cover — optional dependency
    _SqliteSaver = None
    _SQLITE_SAVER_AVAILABLE = False

from app.agents.arbitration import (
    ArbitrationAgent,
    Conflict,
    ConflictReport,
    ConflictType,
    RouteAction,
    TrustScore,
)
from app.agents.base import create_agent
from app.core.config import get_settings
from app.core.event_bus import event_bus
from app.correction.context import build_correction_note
from app.orchestration.nodes import (
    NodeContext,
    classify_error,
    node_arbitration,
    node_clarify,
    node_clarify_confirm,
    node_code_dev,
    node_code_review,
    node_correction,
    node_doc_package,
    node_planning,
    node_static_scan,
    node_unit_test,
)
from app.orchestration.nodes.correction import (
    _coerce_correction_instruction,
    _parse_correction_instruction,
)
from app.orchestration.state import (
    FixScope,
    FixType,
    FIX_TYPE_TARGET_NODE,
    GlobalState,
)

logger = logging.getLogger(__name__)

# ── Node names ──

NODE_CLARIFY = "clarify"
NODE_CLARIFY_CONFIRM = "clarify_confirm"
NODE_PLANNING = "planning"
NODE_CODE_DEV = "code_dev"
NODE_UNIT_TEST = "unit_test"
NODE_STATIC_SCAN = "static_scan"
NODE_CODE_REVIEW = "code_review"
NODE_ARBITRATION = "arbitration"
NODE_CORRECTION = "correction"
NODE_POST_TEST_ROUTER = "post_test_router"
NODE_DOC_PACKAGE = "doc_package"


class AgentOrchestrator:
    """Builds and runs the LangGraph state graph for the 7-agent pipeline."""

    _MAX_AUTO_RESUME_ITERATIONS: int = 50

    def __init__(self, llm_manager=None, observer=None, context_manager=None, db_session_factory=None,
                 tool_whitelist=None, rate_limiter=None, interceptor=None, agent_registry=None):
        self.llm = llm_manager
        self.obs = observer
        self.ctx = context_manager
        self._db_session_factory = db_session_factory
        self._rag_retriever = None
        self._rag_indexer = None
        self._episode_store = None
        self._semantic_store = None
        self._rag_db_ok = True  # set to False when DB is confirmed unreachable

        # ── Harness components ──
        self._tool_whitelist = tool_whitelist
        self._rate_limiter = rate_limiter
        self._interceptor = interceptor
        self._agent_registry = agent_registry

        # Agent instances (unified factory — no per-role subclasses)
        self.clarify = create_agent("clarify_agent", llm_manager=llm_manager, observer=observer)
        self.planning = create_agent("planning_agent", llm_manager=llm_manager, observer=observer)
        self.code_dev = create_agent("code_dev_agent", llm_manager=llm_manager, observer=observer)
        self.unit_test = create_agent("unit_test_agent", llm_manager=llm_manager, observer=observer)
        self.static_scan = create_agent("static_scan_agent", llm_manager=llm_manager, observer=observer)
        self.code_review = create_agent("code_review_agent", llm_manager=llm_manager, observer=observer)
        self.doc_gen = create_agent("doc_gen_agent", llm_manager=llm_manager, observer=observer)
        self.arbitration = ArbitrationAgent(llm_manager=llm_manager, observer=observer)

        # Trust scores (runtime, rebuilt from DB on restore)
        self.trust_scores: dict[str, TrustScore] = {
            "clarify_agent": TrustScore("clarify_agent"),
            "planning_agent": TrustScore("planning_agent"),
            "code_dev_agent": TrustScore("code_dev_agent"),
            "unit_test_agent": TrustScore("unit_test_agent"),
            "static_scan_agent": TrustScore("static_scan_agent"),
            "code_review_agent": TrustScore("code_review_agent"),
            "doc_package_agent": TrustScore("doc_package_agent"),
        }

        self._graph = None
        self._graph_normal = None
        self._graph_tdd = None
        # ── Checkpointer: PostgresSaver when available, otherwise MemorySaver ──
        self._checkpointer = self._create_checkpointer()

        # Verify PERSIST_KEYS matches GlobalState at startup (one-shot warning)
        self._verify_persist_keys()

    def _verify_persist_keys(self) -> None:
        """Log a warning if ``_PERSIST_KEYS`` and ``GlobalState`` fields diverge.

        The two must be kept in sync manually; a mismatch means episodes may
        silently drop new or renamed state fields during persistence.
        """
        try:
            from app.memory.episode_store import _PERSIST_KEYS
            from app.orchestration.state import GlobalState

            state_fields = set(GlobalState.model_fields.keys())
            missing = _PERSIST_KEYS - state_fields  # stale keys that no longer exist
            extra = state_fields - _PERSIST_KEYS - {"messages"}  # new fields not persisted
            if missing:
                logger.warning(
                    "PERSIST_KEYS references non-existent GlobalState fields: %s",
                    sorted(missing),
                )
            if extra:
                logger.warning(
                    "GlobalState fields missing from PERSIST_KEYS (won't be persisted): %s",
                    sorted(extra),
                )
        except Exception:
            pass  # best-effort — don't block startup

    @staticmethod
    def _create_checkpointer():
        """Return the best available checkpointer for the current deployment.

        Priority: PostgresSaver (if DB URL is PostgreSQL) → SqliteSaver
        (zero-dependency local persistence) → MemorySaver (in-memory only).
        """
        db_url = get_settings().database_url

        # 1. PostgresSaver — full DB persistence
        if _POSTGRES_SAVER_AVAILABLE and db_url and "postgresql" in db_url:
            try:
                sync_url = db_url.replace("+asyncpg", "")
                if "postgresql+psycopg" not in sync_url:
                    sync_url = sync_url.replace("postgresql://", "postgresql+psycopg2://")
                checkpointer = _PostgresSaver.from_conn_string(sync_url)
                checkpointer.setup()
                logger.info("Using PostgresSaver for checkpoint persistence")
                return checkpointer
            except Exception as exc:
                logger.warning(
                    "PostgresSaver unavailable (%s), trying SqliteSaver", exc
                )

        # 2. SqliteSaver — local file persistence, zero external dependencies
        if _SQLITE_SAVER_AVAILABLE:
            try:
                import tempfile
                from pathlib import Path

                # Use project-local DB if possible, otherwise temp directory
                db_path = Path(tempfile.gettempdir()) / "codeagentflow_checkpoints.db"
                checkpointer = _SqliteSaver.from_conn_string(str(db_path))
                checkpointer.setup()
                logger.info("Using SqliteSaver at %s for checkpoint persistence", db_path)
                return checkpointer
            except Exception as exc:
                logger.warning(
                    "SqliteSaver unavailable (%s), falling back to MemorySaver", exc
                )

        # 3. MemorySaver — in-memory only (lost on restart)
        logger.info("Using MemorySaver (in-memory checkpoints)")
        return MemorySaver()

    def set_llm_manager(self, mgr):
        """Wire the same LLM manager instance to the orchestrator and all agents."""
        self.llm = mgr
        self.clarify.llm = mgr
        self.planning.llm = mgr
        self.code_dev.llm = mgr
        self.unit_test.llm = mgr
        self.static_scan.llm = mgr
        self.code_review.llm = mgr
        self.doc_gen.llm = mgr
        self.arbitration.llm = mgr

    # ── Node context (lazily built, shared across all node calls) ──

    @property
    def _nctx(self) -> NodeContext:
        """Build a NodeContext carrying all runtime dependencies for node functions."""
        return NodeContext(
            agents={
                "clarify_agent": self.clarify,
                "planning_agent": self.planning,
                "code_dev_agent": self.code_dev,
                "unit_test_agent": self.unit_test,
                "static_scan_agent": self.static_scan,
                "code_review_agent": self.code_review,
                "doc_gen_agent": self.doc_gen,
                "arbitration_agent": self.arbitration,
            },
            trust_scores=self.trust_scores,
            tool_whitelist=self._tool_whitelist,
            rate_limiter=self._rate_limiter,
            interceptor=self._interceptor,
            build_prompt=self._build_prompt,
            inject_rag_context=self._inject_rag_context,
            format_correction_note=self._format_correction_note,
            take_snapshot=self._take_snapshot,
            compute_diff_summary=self._compute_diff_summary,
            force_hitl_for_stalled=self._force_hitl_for_stalled_correction,
            on_rag_index=self._rag_index_artifacts,
        )

    # ── Graph construction ──

    def build(self, tdd_mode: bool = False) -> StateGraph:
        # TDD and normal modes produce different DAG topologies — cache separately
        cache = self._graph_tdd if tdd_mode else self._graph_normal
        if cache is not None:
            return cache

        workflow = StateGraph(GlobalState)

        # Add nodes — clarify comes before planning
        workflow.add_node(NODE_CLARIFY, self._node_clarify)
        workflow.add_node(NODE_CLARIFY_CONFIRM, self._node_clarify_confirm)
        workflow.add_node(NODE_PLANNING, self._node_planning)
        workflow.add_node(NODE_CODE_DEV, self._node_code_dev)
        workflow.add_node(NODE_UNIT_TEST, self._node_unit_test)
        workflow.add_node(NODE_POST_TEST_ROUTER, self._node_post_test_router)
        workflow.add_node(NODE_STATIC_SCAN, self._node_static_scan)
        workflow.add_node(NODE_CODE_REVIEW, self._node_code_review)
        workflow.add_node(NODE_ARBITRATION, self._node_arbitration)
        workflow.add_node(NODE_CORRECTION, self._node_correction)
        workflow.add_node(NODE_DOC_PACKAGE, self._node_doc_package)

        # Entry — clarify runs first
        workflow.set_entry_point(NODE_CLARIFY)

        # Clarify → confirm (HITL checkpoint)
        workflow.add_edge(NODE_CLARIFY, NODE_CLARIFY_CONFIRM)
        workflow.add_conditional_edges(
            NODE_CLARIFY_CONFIRM,
            self._route_clarify,
            {"to_planning": NODE_PLANNING},
        )

        # Planning routing: TDD goes to unit_test, normal goes to code_dev
        workflow.add_conditional_edges(
            NODE_PLANNING,
            self._route_after_planning,
            {
                "to_code_dev": NODE_CODE_DEV,
                "to_unit_test": NODE_UNIT_TEST,
            },
        )

        # code_dev → unit_test (both modes)
        workflow.add_edge(NODE_CODE_DEV, NODE_UNIT_TEST)

        # Post unit_test routing: TDD phase 1 → code_dev, otherwise → post_test_router
        workflow.add_conditional_edges(
            NODE_UNIT_TEST,
            self._route_post_unit_test,
            {
                "to_code_dev": NODE_CODE_DEV,
                "to_post_router": NODE_POST_TEST_ROUTER,
            },
        )

        # post_test_router fan-out to static_scan and code_review (parallel)
        workflow.add_edge(NODE_POST_TEST_ROUTER, NODE_STATIC_SCAN)
        workflow.add_edge(NODE_POST_TEST_ROUTER, NODE_CODE_REVIEW)

        # Fan-in: both converge to arbitration
        workflow.add_edge(NODE_STATIC_SCAN, NODE_ARBITRATION)
        workflow.add_edge(NODE_CODE_REVIEW, NODE_ARBITRATION)

        # Arbitration → correction (all outcomes go through human review)
        workflow.add_edge(NODE_ARBITRATION, NODE_CORRECTION)

        # Correction routing: confirmed → output, targeted → specific agent, otherwise → re-test
        workflow.add_conditional_edges(
            NODE_CORRECTION,
            self._route_correction,
            {
                "to_doc_package": NODE_DOC_PACKAGE,
                "to_unit_test": NODE_UNIT_TEST,
                "to_static_scan": NODE_STATIC_SCAN,
                "to_code_dev": NODE_CODE_DEV,
                "to_code_review": NODE_CODE_REVIEW,
            },
        )

        # Doc package → end
        workflow.add_edge(NODE_DOC_PACKAGE, END)

        # Interrupt points.
        # NOTE: NODE_CODE_DEV is NOT included in interrupt_before for TDD mode.
        # Pausing before code_dev for test review requires a dedicated resume flow
        # (tdd_review_active flag + API endpoint).  For now, users review
        # generated tests via GET /state/{task_id} after unit_test completes.
        interrupt_before = [NODE_CLARIFY_CONFIRM, NODE_CORRECTION]

        graph = workflow.compile(checkpointer=self._checkpointer, interrupt_before=interrupt_before)

        if tdd_mode:
            self._graph_tdd = graph
        else:
            self._graph_normal = graph  # OK: assigned after build(), validated by _graph checks

        return graph

    # ── Routing ──

    def _route_clarify(self, state: GlobalState) -> Literal["to_planning"]:
        return "to_planning"

    def _route_after_planning(self, state: GlobalState) -> Literal["to_code_dev", "to_unit_test"]:
        """TDD mode: planning → unit_test (generate tests from acceptance).
        Normal mode: planning → code_dev (write code first)."""
        if state.tdd_mode:
            return "to_unit_test"
        return "to_code_dev"

    def _route_post_unit_test(self, state: GlobalState) -> Literal["to_code_dev", "to_post_router"]:
        """TDD Phase 1: after test generation, route to code_dev to write code.
        Normal or TDD Phase 2: proceed to review via post_test_router.
        Guard: break the TDD loop on error to prevent infinite retry.
        """
        if state.error:
            return "to_post_router"
        if state.tdd_mode and state.code_dev_output is None:
            return "to_code_dev"
        return "to_post_router"

    def _route_correction(self, state: GlobalState) -> Literal["to_doc_package", "to_unit_test", "to_static_scan", "to_code_dev", "to_code_review"]:
        if state.correction_confirmed:
            return "to_doc_package"
        if state.fix_scope in (FixScope.DOC_ONLY, FixScope.CONFIG):
            return "to_doc_package"
        if state.fix_scope == FixScope.TEST_ONLY:
            return "to_unit_test"

        instr = _coerce_correction_instruction(state.correction_instruction)

        # TARGETED scope: route to code_dev for focused file-level fixes,
        # respecting skip_agents to avoid re-triggering problematic stages.
        if state.fix_scope == FixScope.TARGETED:
            # If user explicitly asked to skip code_dev, route to unit_test instead
            skip = instr.skip_agents if isinstance(instr.skip_agents, list) else []
            if "code_dev_agent" in skip:
                return "to_unit_test"
            if "static_scan_agent" in skip and "code_review_agent" in skip:
                return "to_doc_package"  # nothing left to do
            return "to_code_dev"

        target_node = FIX_TYPE_TARGET_NODE.get(instr.fix_type, NODE_UNIT_TEST)
        return {
            NODE_CODE_DEV: "to_code_dev",
            NODE_STATIC_SCAN: "to_static_scan",
            NODE_CODE_REVIEW: "to_code_review",
            NODE_UNIT_TEST: "to_unit_test",
        }.get(target_node, "to_unit_test")

    # ── Node implementations ──

    async def _node_clarify(self, state: GlobalState) -> dict:
        return await node_clarify(self._nctx, state)

    async def _node_clarify_confirm(self, state: GlobalState) -> dict:
        return await node_clarify_confirm(self._nctx, state)

    async def _node_post_test_router(self, state: GlobalState) -> dict:
        """No-op junction for clean fan-out to static_scan and code_review."""
        return {}

    async def _node_planning(self, state: GlobalState) -> dict:
        return await node_planning(self._nctx, state)

    async def _node_code_dev(self, state: GlobalState) -> dict:
        return await node_code_dev(self._nctx, state)

    async def _node_unit_test(self, state: GlobalState) -> dict:
        return await node_unit_test(self._nctx, state)

    async def _node_static_scan(self, state: GlobalState) -> dict:
        return await node_static_scan(self._nctx, state)

    async def _node_code_review(self, state: GlobalState) -> dict:
        return await node_code_review(self._nctx, state)

    async def _node_arbitration(self, state: GlobalState) -> dict:
        return await node_arbitration(self._nctx, state)

    async def _node_doc_package(self, state: GlobalState) -> dict:
        return await node_doc_package(self._nctx, state)

    async def _node_correction(self, state: GlobalState) -> dict:
        return await node_correction(self._nctx, state)

    # ── RAG helpers ──

    def _get_rag_retriever(self):
        if self._rag_retriever is None and self._db_session_factory is not None:
            from app.rag.retriever import RAGRetriever
            self._rag_retriever = RAGRetriever(llm_manager=self.llm)
        return self._rag_retriever

    def _get_rag_indexer(self):
        if self._rag_indexer is None and self._db_session_factory is not None:
            from app.rag.indexer import RAGIndexer
            self._rag_indexer = RAGIndexer()
        return self._rag_indexer

    @property
    def episode_store(self):
        if self._episode_store is None and self._db_session_factory is not None:
            from app.memory.episode_store import EpisodeStore
            self._episode_store = EpisodeStore(self._db_session_factory)
        return self._episode_store

    @property
    def semantic_store(self):
        if self._semantic_store is None and self._db_session_factory is not None:
            from app.memory.semantic_store import SemanticStore
            self._semantic_store = SemanticStore(self._db_session_factory)
        return self._semantic_store

    async def _inject_rag_context(self, query: str, node: str) -> str:
        """Search RAG for similar chunks and format them as prompt context."""
        retriever = self._get_rag_retriever()
        if retriever is None or self._db_session_factory is None or not self._rag_db_ok:
            return ""
        try:
            # Verify DB is reachable before any RAG operations (query expansion
            # consumes LLM calls and would steal mock responses in test mode).
            from sqlalchemy import text
            async with self._db_session_factory() as db:
                await db.execute(text("SELECT 1"))
            code_type_filter = "python" if node == "code_dev" else None
            async with self._db_session_factory() as db:
                results = await retriever.search(query, db, top_k=3, rerank=True, code_type=code_type_filter)
            if not results:
                return ""
            lines = ["\n## [RAG] 历史相似代码/文档参考"]
            for i, r in enumerate(results):
                source = r.get("source_file", "unknown")
                relevance = r.get("relevance", 0)
                content = r.get("chunk_content", "")[:800]
                lines.append(f"\n### 参考 {i+1} (相关度: {relevance:.2f}, 来源: {source})")
                lines.append(f"```python\n{content}\n```")
            return "\n".join(lines)
        except Exception:
            logger.warning("RAG retrieval failed, disabling for this task", exc_info=True)
            self._rag_db_ok = False
            return ""

    async def _rag_index_artifacts(self, task_id: str, files: list[dict], quality_score: int = 0):
        """Index generated code files into the RAG knowledge base.

        Respects RAG_INDEX_QUALITY_THRESHOLD — code below threshold is skipped
        to prevent low-quality artifacts from polluting the knowledge base.
        """
        indexer = self._get_rag_indexer()
        if indexer is None or self._db_session_factory is None:
            return
        s = get_settings()
        threshold = s.rag.index_quality_threshold
        if quality_score < threshold:
            logger.info(
                f"RAG indexing skipped for task {task_id}: "
                f"quality score {quality_score} < threshold {threshold}"
            )
            return
        try:
            from app.rag.chunker import CodeChunker
            chunker = CodeChunker()
            all_chunks = []
            for f in files:
                path = f.get("path", "untitled.py")
                content = f.get("content", "")
                if not content.strip():
                    continue
                chunks = chunker.chunk_file(path, content, code_type="python")
                all_chunks.extend(c.to_dict() for c in chunks)
            if all_chunks:
                async with self._db_session_factory() as db:
                    await indexer.index_chunks(all_chunks, db)
                    await db.commit()
                logger.info(f"RAG indexed {len(all_chunks)} chunks from task {task_id}")
        except Exception:
            logger.warning("RAG indexing skipped for task %s", task_id, exc_info=True)

    # ── Helpers ──

    @staticmethod
    async def _publish_node_event(task_id: str, node_name: str, state_update: dict) -> None:
        """Publish a ``node_completed`` event to the EventBus.

        Extracted as a shared helper because the same 10-line block is used in
        ``run()``, ``resume_clarify()``, and ``resume()``.
        """
        await event_bus.publish(task_id, {
            "event": "node_completed",
            "node": node_name,
            "current_stage": state_update.get("current_stage", ""),
            "node_timings": state_update.get("node_timings", {}),
            "agent_confidences": state_update.get("agent_confidences", {}),
            "test_results": state_update.get("test_results"),
            "correction_active": state_update.get("correction_active", False),
            "completed": state_update.get("completed", False),
        })

    async def _build_prompt(self, state: GlobalState, agent_role: str) -> str:
        from app.orchestration.nodes.base import sanitize_user_input, wrap_user_content

        # Sanitize user input against prompt injection before embedding in the prompt
        safe_requirement, warnings = sanitize_user_input(state.requirement)
        if warnings:
            logger.warning(
                "Prompt injection pattern detected in task %s (agent=%s): %s",
                state.task_id, agent_role, "; ".join(warnings),
            )

        prompt = f"任务需求：{wrap_user_content(safe_requirement)}"
        note = self._format_correction_note(state, agent_role)
        if note:
            prompt += f"\n\n{note}"
        if self.ctx:
            try:
                ctx_text = await self.ctx.build_prompt(agent_role, state.requirement or state.task_id)
                if ctx_text:
                    prompt = f"{ctx_text}\n\n---\n\n{prompt}"
            except Exception:
                logger.warning("Context build failed, prompt will lack prefix", exc_info=True)
        return prompt

    def _format_correction_note(self, state: GlobalState, agent_role: str) -> str:
        """Build a correction note only if this agent_role is a target for the current fix_type."""
        return build_correction_note(state, agent_role)

    @staticmethod
    def _force_hitl_for_stalled_correction(report: ConflictReport) -> None:
        """Escalate repeated no-diff corrections to HITL."""
        report.conflicts.append(Conflict(
            type=ConflictType.DEADLOCK.value,
            severity=0.9,
            involved_roles=["code_dev_agent", "arbitration_agent"],
            weighted_score=0.9,
            detail="连续修正后代码文件仍未变化，自动修正可能未收敛，需要人工明确目标文件或修复策略。",
            evidence={"reason": "repeated_no_code_diff"},
        ))
        report.total_severity = max(report.total_severity, 0.9)
        report.level = "heavy"
        report.next_action = RouteAction.HITL.value
        report.suggested_fix = (
            "请人工指定需要修改的文件/函数/错误证据；若模型连续返回空 diff，建议缩小修正范围或切换模型。"
        )

    @staticmethod
    def _take_snapshot(state: GlobalState) -> dict:
        """Capture key outputs for pre/post comparison."""
        return {
            "code_dev_files_hash": AgentOrchestrator._hash_code_files(state),
            "unit_test_count": len((state.unit_test_output or {}).get("tests", [])),
            "static_scan_issue_count": len((state.static_scan_output or {}).get("issues", [])),
            "code_review_must_fix_count": len((state.code_review_output or {}).get("must_fix", [])),
        }

    @staticmethod
    def _hash_code_files(state: GlobalState) -> str:
        import hashlib
        files = (state.code_dev_output or {}).get("files", [])
        h = hashlib.sha256()
        for f in sorted(files, key=lambda x: x.get("path", "")):
            h.update((f.get("path", "") + f.get("content", "")).encode("utf-8"))
        return h.hexdigest()

    @staticmethod
    def _compute_diff_summary(before: dict, after: dict) -> str:
        """Return a human-readable summary of what changed."""
        parts = []
        if before.get("code_dev_files_hash") != after.get("code_dev_files_hash"):
            parts.append("代码文件已变更")
        else:
            parts.append("代码文件未变化")
        delta_tests = after.get("unit_test_count", 0) - before.get("unit_test_count", 0)
        if delta_tests:
            parts.append(f"测试用例 {'+' if delta_tests > 0 else ''}{delta_tests}个")
        delta_issues = after.get("static_scan_issue_count", 0) - before.get("static_scan_issue_count", 0)
        if delta_issues:
            parts.append(f"扫描问题 {'+' if delta_issues > 0 else ''}{delta_issues}个")
        delta_fixes = after.get("code_review_must_fix_count", 0) - before.get("code_review_must_fix_count", 0)
        if delta_fixes:
            parts.append(f"评审必改项 {'+' if delta_fixes > 0 else ''}{delta_fixes}个")
        return "; ".join(parts) if parts else "无显著变化"

    # ── Run ──

    async def run(self, task_id: str, requirement: str, config_override: dict | None = None, mock_mode: str = "off", tdd_mode: bool = False, stream_enabled: bool = False, enable_harness: bool = True) -> GlobalState:
        # Reset per-task state: RAG DB reachability is retried per run to avoid
        # one transient DB failure poisoning all subsequent tasks.
        self._rag_db_ok = True
        graph = self.build(tdd_mode=tdd_mode)
        initial = GlobalState(
            task_id=task_id,
            requirement=requirement,
            model_config_override=config_override,
            mock_mode=mock_mode,
            tdd_mode=tdd_mode,
            stream_enabled=stream_enabled,
            enable_harness=enable_harness,
            current_stage="clarify",
        )
        config = {"configurable": {"thread_id": task_id}}

        episode_id = ""
        t_start = time.time()
        if self.episode_store:
            episode = await self.episode_store.create(
                task_id=task_id,
                requirement=requirement,
                config_snapshot=config_override,
                mock_mode=mock_mode,
            )
            episode_id = episode.episode_id

        try:
            async for chunk in graph.astream(initial, config, stream_mode="updates"):
                for node_name, state_update in chunk.items():
                    if node_name == "__interrupt__":
                        continue
                    if state_update is None:
                        continue

                    if self.episode_store and episode_id:
                        await self.episode_store.update_stage(episode_id, node_name, state_update)

                    await self._publish_node_event(task_id, node_name, state_update)

            # Auto-resume through interrupts that don't need human input.
            # The only real HITL pauses are clarify (clarification_active=True)
            # and correction (correction_active=True).  Everything else can
            # auto-resume — the graph will stop at the next real pause or end.
            current = graph.get_state(config)
            iteration = 0
            while current and current.next:
                iteration += 1
                if iteration > self._MAX_AUTO_RESUME_ITERATIONS:
                    logger.error(
                        f"Auto-resume exceeded {self._MAX_AUTO_RESUME_ITERATIONS} "
                        f"iterations for task={task_id} — possible routing cycle, aborting"
                    )
                    raise RuntimeError(
                        f"Pipeline routing cycle detected for task {task_id} "
                        f"after {self._MAX_AUTO_RESUME_ITERATIONS} auto-resume iterations"
                    )
                values = current.values or {}
                if values.get("correction_active") or values.get("clarification_active"):
                    break

                async for chunk in graph.astream(None, config, stream_mode="updates"):
                    for node_name, state_update in chunk.items():
                        if node_name == "__interrupt__":
                            continue
                        if state_update is None:
                            continue

                        if self.episode_store and episode_id:
                            await self.episode_store.update_stage(episode_id, node_name, state_update)

                        await self._publish_node_event(task_id, node_name, state_update)

                current = graph.get_state(config)
                if current and current.values and current.values.get("completed"):
                    break

            final_state = self.get_state(task_id)

            if self.episode_store and episode_id and final_state:
                await self.episode_store.mark_delivered(
                    episode_id=episode_id,
                    quality_score=final_state.quality_score,
                    package_version=final_state.package_version,
                    total_tokens=final_state.token_usage.get("total", 0),
                    wall_time_ms=int((time.time() - t_start) * 1000),
                    agent_confidences=final_state.agent_confidences,
                )
                if self.semantic_store:
                    await self.semantic_store.extract_from_episode(episode_id)

            # Only clean up checkpoint when pipeline truly completed.
            # When correction/clarify is active, the checkpoint must survive
            # for the subsequent resume()/resume_clarify() call.
            if final_state and final_state.completed:
                self._clear_checkpoint(task_id)

            return final_state
        except Exception as exc:
            if self.episode_store and episode_id:
                await self.episode_store.mark_failed(episode_id, str(exc), classify_error(exc, "orchestrator"))
            raise

    async def resume_clarify(
        self,
        task_id: str,
        answers: str = "",
        confirmed: bool = False,
    ) -> GlobalState:
        """Resume a clarification-paused pipeline with user answers.

        Injects answers into the checkpoint, then resumes graph execution
        through clarify_confirm → planning → ... rest of pipeline.
        """
        current = await self.get_or_recover_state(task_id)
        if current is None:
            raise RuntimeError(f"No checkpoint or episode found for task {task_id}")

        graph = self.build(tdd_mode=current.tdd_mode)

        if self.get_state(task_id) is None:
            if current.clarification_active:
                logger.warning(
                    f"Task {task_id}: checkpoint lost (cold restart), cannot resume clarification."
                )
            return current

        config = {"configurable": {"thread_id": task_id}}

        # Inject human answers into the checkpoint
        graph.update_state(config, {
            "clarification_input": answers,
            "clarification_confirmed": confirmed or not answers,
            "clarification_active": False,
        })

        t_start = time.time()
        episode_id = ""
        if self.episode_store:
            latest = await self.episode_store.get_latest(task_id)
            if latest:
                episode_id = latest.episode_id

        try:
            async for chunk in graph.astream(None, config, stream_mode="updates"):
                for node_name, state_update in chunk.items():
                    if node_name == "__interrupt__":
                        continue
                    if state_update is None:
                        continue

                    if self.episode_store and episode_id:
                        await self.episode_store.update_stage(episode_id, node_name, state_update)

                    await self._publish_node_event(task_id, node_name, state_update)

            return self.get_state(task_id)
        except Exception as exc:
            if self.episode_store and episode_id:
                await self.episode_store.mark_failed(episode_id, str(exc), classify_error(exc, "orchestrator"))
            raise

    async def resume(
        self,
        task_id: str,
        correction_input: str = "",
        confirmed: bool = False,
        fix_scope: str = "full",
        fix_type: str = "",
        target_file: str | None = None,
        target_line: int | None = None,
        priority: str = "medium",
    ) -> GlobalState:
        current = await self.get_or_recover_state(task_id)
        if current is None:
            raise RuntimeError(f"No checkpoint or episode found for task {task_id}")

        graph = self.build(tdd_mode=current.tdd_mode)

        # Check if MemorySaver has a live checkpoint (required for graph resume)
        if self.get_state(task_id) is None:
            # Cold start: episode exists but MemorySaver is empty.
            # We can return the recovered state but cannot resume graph execution.
            if current.correction_active:
                logger.warning(
                    f"Task {task_id}: checkpoint lost (cold restart), cannot resume correction. "
                    "Re-submit the task to start a new pipeline run."
                )
            return current
        config = {"configurable": {"thread_id": task_id}}
        # Pre-parse the instruction so fix_scope routing works correctly
        instr = _parse_correction_instruction(correction_input)
        if fix_type:
            instr.fix_type = FixType(fix_type)
        if fix_scope and fix_scope != "full":
            instr.fix_scope = FixScope(fix_scope)
        if target_file:
            instr.target_file = target_file
        if target_line is not None:
            instr.target_line = target_line
        if priority:
            instr.priority = priority
        graph.update_state(config, {
            "correction_input": correction_input,
            "correction_confirmed": confirmed,
            "correction_active": False,
            "correction_instruction": instr.model_dump(),
            "fix_scope": instr.fix_scope.value,
        })

        t_start = time.time()
        episode_id = ""
        if self.episode_store:
            latest = await self.episode_store.get_latest(task_id)
            if latest:
                episode_id = latest.episode_id

        try:
            async for chunk in graph.astream(None, config, stream_mode="updates"):
                for node_name, state_update in chunk.items():
                    if node_name == "__interrupt__":
                        continue
                    if state_update is None:
                        continue

                    if self.episode_store and episode_id:
                        await self.episode_store.update_stage(episode_id, node_name, state_update)

                    await self._publish_node_event(task_id, node_name, state_update)

            final_state = self.get_state(task_id)

            if self.episode_store and episode_id and final_state:
                if final_state.completed:
                    await self.episode_store.mark_delivered(
                        episode_id=episode_id,
                        quality_score=final_state.quality_score,
                        package_version=final_state.package_version,
                        total_tokens=final_state.token_usage.get("total", 0),
                        wall_time_ms=int((time.time() - t_start) * 1000),
                        agent_confidences=final_state.agent_confidences,
                    )
                    if self.semantic_store:
                        await self.semantic_store.extract_from_episode(episode_id)
                else:
                    ch = [r.model_dump() if not isinstance(r, dict) else r for r in final_state.correction_history]
                    await self.episode_store.record_correction(episode_id, ch, {})

            return final_state
        except Exception as exc:
            if self.episode_store and episode_id:
                await self.episode_store.mark_failed(episode_id, str(exc), classify_error(exc, "orchestrator"))
            raise

    def get_state(self, task_id: str) -> GlobalState | None:
        graph = self.build()
        config = {"configurable": {"thread_id": task_id}}
        state = graph.get_state(config)
        if state and state.values:
            return GlobalState(**state.values)
        return None

    async def get_or_recover_state(self, task_id: str) -> GlobalState | None:
        """Get state from MemorySaver; fall back to episode-based recovery on cold start."""
        state = self.get_state(task_id)
        if state is not None:
            return state
        return await self._recover_from_episode(task_id)

    async def _recover_from_episode(self, task_id: str) -> GlobalState | None:
        """Reconstruct GlobalState from the latest persisted episode."""
        if not self.episode_store:
            return None
        try:
            episode = await self.episode_store.get_latest(task_id)
            if episode is None:
                return None
            state_dict = self.episode_store.to_state_dict(episode)
            return GlobalState(**state_dict)
        except Exception:
            logger.warning(f"Episode recovery failed for task {task_id}", exc_info=True)
            return None

    # Max number of checkpoints allowed in MemorySaver before eviction.
    # PostgresSaver is not affected — its storage is bounded by the DB.
    # Default 500 — override via HARNESS_CHECKPOINT_MAX_ENTRIES env var.

    def _get_checkpoint_limit(self) -> int:
        try:
            from app.core.config import get_settings
            return get_settings().harness.checkpoint_max_entries
        except Exception:
            return 500

    def _clear_checkpoint(self, task_id: str) -> None:
        """Remove a completed task's checkpoint to prevent stale state leakage."""
        try:
            if hasattr(self._checkpointer, "delete_thread"):
                # PostgresSaver / MemorySaver: accepts thread_id string
                self._checkpointer.delete_thread(task_id)
            elif hasattr(self._checkpointer, "storage"):
                # Older MemorySaver — keyed by config dict
                config = {"configurable": {"thread_id": task_id}}
                self._checkpointer.storage.pop(config["configurable"], None)
            # Prune oldest checkpoints if storage is still growing
            self._prune_checkpoints()
        except Exception:
            logger.warning(f"Failed to clear checkpoint for {task_id}", exc_info=True)

    def _prune_checkpoints(self) -> None:
        """Evict oldest checkpoints when MemorySaver storage exceeds the limit.

        This only applies to MemorySaver (in-memory).  PostgresSaver/SqliteSaver
        store checkpoints in a database table and are not bounded here.
        """
        storage = getattr(self._checkpointer, "storage", None)
        if storage is None:
            return
        limit = self._get_checkpoint_limit()
        excess = len(storage) - limit
        if excess <= 0:
            return
        logger.warning(
            "MemorySaver checkpoint count %d exceeds limit %d, pruning %d oldest",
            len(storage), limit, excess,
        )
        # InMemorySaver storage: str thread_id → nested dict.
        # We have no timestamps, so remove arbitrary thread_ids.
        for key in list(storage.keys())[:excess]:
            storage.pop(key, None)

    def reset(self):
        self.arbitration.clear_history()
        self.trust_scores = {
            role: TrustScore(role) for role in self.trust_scores
        }
        # Never reset _graph or _checkpointer — doing so loses all previous
        # task states. Each pipeline run uses a unique thread_id (task_id)
        # so checkpoints are isolated without needing a fresh MemorySaver.
        # Clear per-mode caches so a mode-switched build() regenerates.
        self._graph_normal = None
        self._graph_tdd = None

    async def close(self):
        """Close the checkpointer and embedding provider before disposal.

        Called by ``reset_orchestrator()`` when replacing the orchestrator singleton.
        MemorySaver has no connections — this is a no-op in that case.
        """
        # Close embedding provider (httpx client cleanup)
        if self._semantic_store is not None:
            try:
                await self._semantic_store.close()
            except Exception:
                logger.warning("Failed to close semantic store", exc_info=True)

        if self._checkpointer is not None:
            try:
                # PostgresSaver / AsyncPostgresSaver expose an aclose() method
                if hasattr(self._checkpointer, "aclose"):
                    await self._checkpointer.aclose()
                elif hasattr(self._checkpointer, "close"):
                    await self._checkpointer.close()
            except Exception:
                logger.warning("Failed to close checkpointer", exc_info=True)
            self._checkpointer = None

