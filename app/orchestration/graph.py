from __future__ import annotations

import ast
import asyncio
import io
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from typing import Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from app.agents.arbitration import (
    ArbitrationAgent,
    Conflict,
    ConflictReport,
    ConflictType,
    RouteAction,
    TrustScore,
)
from app.agents.base import (
    CodeDevAgent,
    CodeReviewAgent,
    DocGenAgent,
    PlanningAgent,
    StaticScanAgent,
    UnitTestAgent,
)
from app.agents.self_check import check_agent_output
from app.core.config import get_settings
from app.core.event_bus import event_bus
from app.correction.context import build_correction_note
from app.delivery.formatters import (
    fmt_overview_readme,
    fmt_plan_md,
    fmt_review_md,
    fmt_scan_md,
    split_doc_sections,
)
from app.delivery.inspectors import (
    extract_fastapi_routes,
    extract_imports,
    extract_pydantic_models,
)
from app.delivery.manifests import (
    generate_changelog,
    generate_dockerfile,
    generate_makefile,
    generate_requirements_txt,
)
from app.delivery.quality import quality_gate
from app.delivery.self_check import (
    fmt_delivery_self_check_md,
    run_delivery_self_check,
    write_generated_files,
)
from app.orchestration.state import (
    FIX_TYPE_INJECTION_TARGETS,
    FIX_TYPE_TARGET_NODE,
    CorrectionInstruction,
    CorrectionRecord,
    FixScope,
    FixType,
    GlobalState,
)

logger = logging.getLogger(__name__)

# ── Node names ──

NODE_PLANNING = "planning"
NODE_CODE_DEV = "code_dev"
NODE_UNIT_TEST = "unit_test"
NODE_STATIC_SCAN = "static_scan"
NODE_CODE_REVIEW = "code_review"
NODE_ARBITRATION = "arbitration"
NODE_CORRECTION = "correction"
NODE_DOC_PACKAGE = "doc_package"


# ── Error classification ──

ERROR_TYPES = {
    "LLM_API_ERROR": {"label": "LLM API 错误", "icon": "🌐"},
    "LLM_AUTH_ERROR": {"label": "API Key 无效", "icon": "🔑"},
    "LLM_RATE_LIMIT": {"label": "API 频率限制", "icon": "⏳"},
    "LLM_TIMEOUT": {"label": "请求超时", "icon": "⏱️"},
    "LLM_CONNECTION_ERROR": {"label": "连接失败", "icon": "🔌"},
    "LLM_SERVER_ERROR": {"label": "LLM 服务异常", "icon": "🔥"},
    "LLM_ALL_EXHAUSTED": {"label": "所有模型不可用", "icon": "💥"},
    "PROVIDER_UNKNOWN": {"label": "未知厂商", "icon": "❓"},
    "AGENT_ERROR": {"label": "Agent 执行异常", "icon": "⚠️"},
}


def _classify_error(exc: Exception, node: str) -> dict:
    """Classify an exception into a structured error info dict."""
    msg = str(exc)

    # LLM API HTTP status codes
    m = re.search(r"LLM API error (\d{3})", msg)
    if m:
        code = int(m.group(1))
        if code == 401:
            return {"code": "LLM_AUTH_ERROR", "type": "llm", "message": msg, "stage": node,
                    "hint": "请检查 API Key 是否正确，或到对应厂商平台确认 Key 是否有效"}
        if code == 429:
            return {"code": "LLM_RATE_LIMIT", "type": "llm", "message": msg, "stage": node,
                    "hint": "API 调用频率过高，请稍后重试或切换到其他厂商"}
        if code in (500, 502, 503):
            return {"code": "LLM_SERVER_ERROR", "type": "llm", "message": msg, "stage": node,
                    "hint": "LLM 服务端异常，可尝试切换厂商或稍后重试"}
        return {"code": "LLM_API_ERROR", "type": "llm", "message": msg, "stage": node,
                "hint": f"LLM API 返回 HTTP {code}，请检查厂商服务状态"}

    if "timed out" in msg.lower():
        return {"code": "LLM_TIMEOUT", "type": "llm", "message": msg, "stage": node,
                "hint": "LLM 响应超时，请检查网络连接或增加超时时间、切换更快的模型"}

    if "all providers exhausted" in msg.lower():
        return {"code": "LLM_ALL_EXHAUSTED", "type": "llm", "message": msg, "stage": node,
                "hint": "所有配置的 LLM 厂商均已失败，请检查 API Key 和网络连接后重试"}

    if "unknown provider" in msg.lower():
        return {"code": "PROVIDER_UNKNOWN", "type": "config", "message": msg, "stage": node,
                "hint": "选择的 LLM 厂商不支持，请切换为其他厂商"}

    if "connection" in msg.lower() or "connect" in msg.lower():
        return {"code": "LLM_CONNECTION_ERROR", "type": "llm", "message": msg, "stage": node,
                "hint": "无法连接 LLM 服务，请检查网络或 Base URL 是否正确"}

    # Check for nested runtime error (fallback chain)
    if "RuntimeError" in msg and "api error" in msg.lower():
        return _classify_error(RuntimeError(msg.split("RuntimeError: ", 1)[-1] if "RuntimeError: " in msg else msg), node)

    return {"code": "AGENT_ERROR", "type": "internal", "message": msg, "stage": node,
            "hint": f"Agent 执行异常，请查看完整错误信息或尝试重新提交"}


def _error_result(exc: Exception, node: str) -> dict:
    """Build a node return dict with structured error info."""
    err_info = _classify_error(exc, node)
    logger.warning(f"[{node}] {err_info['code']}: {err_info['message'][:200]}")
    return {"error": str(exc), "error_info": err_info, "current_stage": node}


def _check_empty_output(raw_json: dict, agent_role: str) -> dict | None:
    """Return error dict if agent produced empty output, else None."""
    check = check_agent_output(agent_role, raw_json)
    if not check.passed:
        msg = f"{agent_role} 输出自检失败：{'; '.join(check.issues[:5])}"
        return _error_result(RuntimeError(msg), agent_role)
    return None


class AgentOrchestrator:
    """Builds and runs the LangGraph state graph for the 7-agent pipeline."""

    def __init__(self, llm_manager=None, observer=None, context_manager=None, db_session_factory=None):
        self.llm = llm_manager
        self.obs = observer
        self.ctx = context_manager
        self._db_session_factory = db_session_factory
        self._rag_retriever = None
        self._rag_indexer = None
        self._episode_store = None
        self._semantic_store = None
        self._rag_db_ok = True  # set to False when DB is confirmed unreachable

        # Agent instances
        self.planning = PlanningAgent(llm_manager=llm_manager, observer=observer)
        self.code_dev = CodeDevAgent(llm_manager=llm_manager, observer=observer)
        self.unit_test = UnitTestAgent(llm_manager=llm_manager, observer=observer)
        self.static_scan = StaticScanAgent(llm_manager=llm_manager, observer=observer)
        self.code_review = CodeReviewAgent(llm_manager=llm_manager, observer=observer)
        self.doc_gen = DocGenAgent(llm_manager=llm_manager, observer=observer)
        self.arbitration = ArbitrationAgent(llm_manager=llm_manager, observer=observer)

        # Trust scores (runtime, rebuilt from DB on restore)
        self.trust_scores: dict[str, TrustScore] = {
            "planning_agent": TrustScore("planning_agent"),
            "code_dev_agent": TrustScore("code_dev_agent"),
            "unit_test_agent": TrustScore("unit_test_agent"),
            "static_scan_agent": TrustScore("static_scan_agent"),
            "code_review_agent": TrustScore("code_review_agent"),
            "doc_package_agent": TrustScore("doc_package_agent"),
        }

        self._graph = None
        self._checkpointer = MemorySaver()

    # ── Graph construction ──

    def build(self) -> StateGraph:
        if self._graph is not None:
            return self._graph

        workflow = StateGraph(GlobalState)

        # Add nodes
        workflow.add_node(NODE_PLANNING, self._node_planning)
        workflow.add_node(NODE_CODE_DEV, self._node_code_dev)
        workflow.add_node(NODE_UNIT_TEST, self._node_unit_test)
        workflow.add_node(NODE_STATIC_SCAN, self._node_static_scan)
        workflow.add_node(NODE_CODE_REVIEW, self._node_code_review)
        workflow.add_node(NODE_ARBITRATION, self._node_arbitration)
        workflow.add_node(NODE_CORRECTION, self._node_correction)
        workflow.add_node(NODE_DOC_PACKAGE, self._node_doc_package)

        # Entry
        workflow.set_entry_point(NODE_PLANNING)

        # Linear: planning → code_dev → unit_test
        workflow.add_edge(NODE_PLANNING, NODE_CODE_DEV)
        workflow.add_edge(NODE_CODE_DEV, NODE_UNIT_TEST)
        # Parallel fan-out: static_scan and code_review run concurrently after unit_test
        workflow.add_edge(NODE_UNIT_TEST, NODE_STATIC_SCAN)
        workflow.add_edge(NODE_UNIT_TEST, NODE_CODE_REVIEW)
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

        # Compile with checkpointer for interrupt/resume support
        self._graph = workflow.compile(checkpointer=self._checkpointer, interrupt_before=[NODE_CORRECTION])
        return self._graph

    # ── Routing ──

    def _route_correction(self, state: GlobalState) -> Literal["to_doc_package", "to_unit_test", "to_static_scan", "to_code_dev", "to_code_review"]:
        if state.correction_confirmed:
            return "to_doc_package"
        if state.fix_scope in (FixScope.DOC_ONLY, FixScope.CONFIG):
            return "to_doc_package"
        if state.fix_scope == FixScope.TEST_ONLY:
            return "to_unit_test"

        instr = self._coerce_correction_instruction(state.correction_instruction)
        target_node = FIX_TYPE_TARGET_NODE.get(instr.fix_type, NODE_UNIT_TEST)
        return {
            NODE_CODE_DEV: "to_code_dev",
            NODE_STATIC_SCAN: "to_static_scan",
            NODE_CODE_REVIEW: "to_code_review",
            NODE_UNIT_TEST: "to_unit_test",
        }.get(target_node, "to_unit_test")

    # ── Node implementations ──

    async def _node_planning(self, state: GlobalState) -> dict:
        if state.error and state.completed:
            return {"current_stage": "planning"}
        t0 = time.time()
        try:
            prompt = await self._build_prompt(state, "planning_agent")
            rag_ctx = await self._inject_rag_context(state.requirement, "planning")
            if rag_ctx:
                prompt = f"{rag_ctx}\n\n---\n\n{prompt}"
            output = await self._execute_agent_with_retry(
                self.planning, state.task_id, state.requirement, prompt, NODE_PLANNING,
            )
            if output.raw_json == {} or output.raw_json is None:
                return _check_empty_output(output.raw_json, "planning_agent")
            return {
                "planning_output": output.raw_json,
                "agent_confidences": {**state.agent_confidences, "planning_agent": output.confidence},
                "current_stage": "planning_done",
                "node_timings": {**state.node_timings, NODE_PLANNING: round(time.time() - t0, 3)},
            }
        except Exception as exc:
            return _error_result(exc, NODE_PLANNING)

    async def _node_code_dev(self, state: GlobalState) -> dict:
        """Sequential task refinement: generate code one sub_task at a time, with AST gate."""
        if state.error:
            return {"current_stage": "code_dev"}
        t0 = time.time()
        # Save previous output for delta scan comparison
        if state.code_dev_output:
            state.code_dev_output_prev = state.code_dev_output
        try:
            plan = state.planning_output or {}
            sub_tasks = sorted(plan.get("sub_tasks", []), key=lambda t: t.get("order", 0))

            if not sub_tasks:
                return {"current_stage": "error", "error": "Planning output has no sub_tasks"}

            all_files = []
            completed = self._init_completed_cache(plan)

            for task in sub_tasks:
                deps_summary = self._deps_summary(completed, task.get("dependencies", []))
                prompt = self._build_task_prompt(task, deps_summary, state.requirement)
                rag_ctx = await self._inject_rag_context(
                    f"{state.requirement} {task.get('description', '')} {task.get('phase', '')}", "code_dev",
                )
                if rag_ctx:
                    prompt = f"{rag_ctx}\n\n---\n\n{prompt}"
                output = await self._execute_agent_with_retry(
                    self.code_dev, state.task_id, state.requirement, prompt, NODE_CODE_DEV,
                )
                if _check_empty_output(output.raw_json, "code_dev_agent"):
                    continue

                task_files = output.raw_json.get("files", [])

                # AST syntax gate
                for f in task_files:
                    content = f.get("content", "")
                    path = f.get("path", "untitled.py")
                    if not str(path).endswith(".py"):
                        continue
                    for attempt in range(2):
                        try:
                            ast.parse(content)
                            break
                        except SyntaxError as e:
                            logger.warning(f"code_dev: syntax error in {path} (attempt {attempt+1}): {e}")
                            if attempt == 0:
                                fixed = await self._self_debug_file(content, str(e), state.task_id)
                                if fixed:
                                    f["content"] = fixed
                            else:
                                f["content"] = f"# SYNTAX ERROR (unrecovered): {e}\n# Original content was:\n{content}"

                all_files.extend(task_files)
                self._update_completed_cache(completed, task_files, task.get("task_id", "?"))

            confidence = 0.85 if all_files else 0.3
            return {
                "code_dev_output": {
                    "files": all_files,
                    "summary": f"Generated {len(all_files)} file(s) across {len(sub_tasks)} task(s)",
                },
                "agent_confidences": {**state.agent_confidences, "code_dev_agent": confidence},
                "current_stage": "code_dev_done",
                "node_timings": {**state.node_timings, NODE_CODE_DEV: round(time.time() - t0, 3)},
            }
        except Exception as exc:
            return _error_result(exc, NODE_CODE_DEV)

    async def _node_unit_test(self, state: GlobalState) -> dict:
        if state.error:
            return {"current_stage": "unit_test"}
        t0 = time.time()
        try:
            code_text = self._fmt_code(state)
            acceptance_text = self._fmt_acceptance(state)
            correction_note = self._format_correction_note(state, "unit_test_agent")
            prompt = (
                f"## 原始需求\n{state.requirement}\n\n"
                f"## 验收标准\n{acceptance_text}\n\n"
                f"## 代码\n{code_text}"
                f"\n\n{correction_note}" if correction_note else ""
            )
            output = await self._execute_agent_with_retry(
                self.unit_test, state.task_id, state.requirement, prompt, NODE_UNIT_TEST,
            )
            if err := _check_empty_output(output.raw_json, "unit_test_agent"):
                return err
            # AST syntax gate with self-debug retry
            tests = output.raw_json.get("tests", [])
            for t in tests:
                content = t.get("content", "")
                path = t.get("path", "untitled_test.py")
                for attempt in range(2):
                    try:
                        ast.parse(content)
                        break
                    except SyntaxError as e:
                        logger.warning(f"unit_test: syntax error in {path} (attempt {attempt+1}): {e}")
                        if attempt == 0:
                            fixed = await self._self_debug_file(content, str(e), state.task_id)
                            if fixed:
                                t["content"] = fixed
                        else:
                            t["content"] = f"# SYNTAX ERROR (unrecovered): {e}\n# Original:\n{content[:2000]}"

            # ── Sandbox execution: actually run pytest ──
            test_results = None
            if state.mock_mode == "off":
                code_files = (state.code_dev_output or {}).get("files", [])
                test_results = self._run_pytest_sandbox(code_files, tests)
                if not test_results.get("skipped"):
                    logger.info(
                        f"unit_test sandbox: {test_results.get('passed', 0)} passed, "
                        f"{test_results.get('failed', 0)} failed, "
                        f"{test_results.get('errors', 0)} errors"
                    )
            else:
                test_results = {
                    "passed": max(1, len(tests) * 3), "failed": 0, "errors": 0,
                    "total": max(1, len(tests) * 3), "all_passed": True, "mock": True,
                    "summary": "Mock mode — tests assumed passing",
                }

            return {
                "unit_test_output": output.raw_json,
                "test_results": test_results,
                "agent_confidences": {**state.agent_confidences, "unit_test_agent": output.confidence},
                "current_stage": "unit_test_done",
                "node_timings": {**state.node_timings, NODE_UNIT_TEST: round(time.time() - t0, 3)},
            }
        except Exception as exc:
            return _error_result(exc, NODE_UNIT_TEST)

    async def _node_static_scan(self, state: GlobalState) -> dict:
        if state.error:
            return {}
        t0 = time.time()
        try:
            # Run external tools (ruff + bandit) on generated code
            tool_output = None
            if state.mock_mode == "off":
                try:
                    with tempfile.TemporaryDirectory(prefix="static_scan_") as work_dir:
                        self._write_code_to_temp_dir(state, work_dir)
                        tool_output = {
                            "ruff": self._run_ruff(work_dir),
                            "bandit": self._run_bandit(work_dir),
                        }
                except Exception as exc:
                    logger.warning(f"static_scan: tool execution failed: {exc}, falling back to LLM-only")

            is_retry = state.fix_count > 0
            code_text = self._fmt_code(state, delta_only=is_retry)
            acceptance_text = self._fmt_acceptance(state)
            tool_results = self._fmt_tool_results(tool_output)
            correction_note = self._format_correction_note(state, "static_scan_agent")
            prompt = (
                f"## 原始需求\n{state.requirement}\n\n"
                f"## 验收标准\n{acceptance_text}\n\n"
                f"## 工具检测结果\n{tool_results}\n\n"
                f"## 代码\n{code_text}"
                f"\n\n{correction_note}" if correction_note else ""
            )
            output = await self._execute_agent_with_retry(
                self.static_scan, state.task_id, state.requirement, prompt, NODE_STATIC_SCAN,
            )
            if err := _check_empty_output(output.raw_json, "static_scan_agent"):
                return err
            return {
                "static_scan_output": output.raw_json,
                "agent_confidences": {**state.agent_confidences, "static_scan_agent": output.confidence},
                "node_timings": {**state.node_timings, NODE_STATIC_SCAN: round(time.time() - t0, 3)},
            }
        except Exception as exc:
            return _error_result(exc, NODE_STATIC_SCAN)

    async def _node_code_review(self, state: GlobalState) -> dict:
        if state.error:
            return {}
        t0 = time.time()
        try:
            is_retry = state.fix_count > 0
            code_text = self._fmt_code(state, delta_only=is_retry)
            scan_text = self._fmt_scan(state)
            acceptance_text = self._fmt_acceptance(state)
            correction_note = self._format_correction_note(state, "code_review_agent")
            # Note: static_scan runs in parallel — may not be available on first pass
            scan_available = bool(state.static_scan_output and state.static_scan_output.get("issues"))
            if scan_available:
                scan_section = f"## 静态扫描结果\n{scan_text}"
            else:
                scan_section = "## 静态扫描结果\n（静态扫描与本节点并行执行，结果暂不可用；请直接基于代码进行评审）"
            prompt = (
                f"## 原始需求\n{state.requirement}\n\n"
                f"## 验收标准\n{acceptance_text}\n\n"
                f"## 代码\n{code_text}\n\n"
                f"{scan_section}"
                f"{self._fmt_test_results(state)}"
            )
            if correction_note:
                prompt += f"\n\n{correction_note}"
            output = await self._execute_agent_with_retry(
                self.code_review, state.task_id, state.requirement, prompt, NODE_CODE_REVIEW,
            )
            if err := _check_empty_output(output.raw_json, "code_review_agent"):
                return err
            return {
                "code_review_output": output.raw_json,
                "agent_confidences": {**state.agent_confidences, "code_review_agent": output.confidence},
                "node_timings": {**state.node_timings, NODE_CODE_REVIEW: round(time.time() - t0, 3)},
            }
        except Exception as exc:
            return _error_result(exc, NODE_CODE_REVIEW)

    async def _node_arbitration(self, state: GlobalState) -> dict:
        if state.error:
            return {"current_stage": "error", "completed": True}
        t0 = time.time()
        try:
            agent_outputs = self._collect_outputs(state)

            if not agent_outputs:
                return {
                    "arbitration_report": ConflictReport(task_id=state.task_id).to_dict(),
                    "correction_active": True,
                }

            # Inject correction/hitl input into requirement if present
            requirement = state.requirement
            note = self._format_correction_note(state, "arbitration_agent")
            if note:
                requirement = f"{requirement}\n\n{note}"

            # Correction verification: compare against pre-correction snapshot
            correction_verification = ""
            correction_stalled = False
            if state.correction_snapshot:
                current_snapshot = self._take_snapshot(state)
                diff = self._compute_diff_summary(state.correction_snapshot, current_snapshot)
                correction_verification = f"\n\n[修正效果验证] {diff}"
                if "未变化" in diff and state.fix_count > 0:
                    correction_verification += "\n⚠️ 代码未发生变更，修正可能未生效"
                correction_stalled = "代码文件未变化" in diff and state.fix_count >= 2

            report = await self.arbitration.arbitrate(
                task_id=state.task_id,
                agent_outputs=agent_outputs,
                trust_scores=self.trust_scores,
                original_requirement=requirement + correction_verification + self._fmt_test_results(state),
                acceptance_context=self._fmt_acceptance(state),
                scan_context=self._fmt_scan(state),
                review_context=self._fmt_review(state),
            )

            # Update trust scores
            if correction_stalled:
                self._force_hitl_for_stalled_correction(report)

            # Update trust scores
            self.arbitration.record_arbitration_result(self.trust_scores, report)

            next_fix_count = state.fix_count
            if report.is_fix_once:
                next_fix_count += 1

            return {
                "arbitration_report": report.to_dict(),
                "fix_count": next_fix_count,
                "correction_active": True,
                "current_stage": "arbitration_done",
                "node_timings": {**state.node_timings, NODE_ARBITRATION: round(time.time() - t0, 3)},
            }
        except Exception as exc:
            return _error_result(exc, NODE_ARBITRATION)

    async def _node_doc_package(self, state: GlobalState) -> dict:
        """Generate documentation via LLM then package all deliverables into a versioned zip archive."""
        if state.error:
            return {"current_stage": "completed", "completed": True}
        t0 = time.time()
        try:
            # ── AST-based hard facts extraction ──
            code_files = (state.code_dev_output or {}).get("files", [])
            imports_list = extract_imports(code_files)
            ast_routes = extract_fastapi_routes(code_files)
            pydantic_models = extract_pydantic_models(code_files)

            # Version based on correction history
            version = max(1, len(state.correction_history) + 1)

            # ── Phase 1: LLM document generation with full context ──
            prompt_parts = [f"## 任务需求\n{state.requirement}"]
            if state.planning_output:
                prompt_parts.append(f"## 规划文档\n{self._fmt_plan(state)}")
            if state.code_dev_output:
                prompt_parts.append(f"## 生成的代码\n{self._fmt_code(state)}")
            if state.unit_test_output:
                tests = state.unit_test_output.get("tests", [])
                coverage = state.unit_test_output.get("coverage_estimate", "N/A")
                prompt_parts.append(f"## 测试（覆盖率 {coverage}）\n共 {len(tests)} 个测试文件")
            if state.static_scan_output:
                prompt_parts.append(f"## 安全扫描结果\n{self._fmt_scan(state)}")
            if state.code_review_output:
                prompt_parts.append(f"## 代码评审\n{self._fmt_review(state)}")

            # Inject AST-extracted hard facts
            if ast_routes:
                routes_text = "\n".join(
                    f"- {r['method']} {r['path']} → {r['handler']} (file: {r['file']})"
                    for r in ast_routes
                )
                prompt_parts.append(f"## [硬事实] AST 提取的 API 端点清单（文档必须覆盖所有端点，不得遗漏）\n{routes_text}")
            if pydantic_models:
                models_text = "\n".join(
                    f"- {m['name']} (file: {m['file']}): fields={m['fields']}"
                    for m in pydantic_models
                )
                prompt_parts.append(f"## [硬事实] AST 提取的数据模型\n{models_text}")
            if imports_list:
                prompt_parts.append(f"## [硬事实] 代码导入的第三方库\n{', '.join(imports_list)}")

            # Correction context for CHANGELOG
            if state.correction_history:
                changelog_entries = []
                for r in state.correction_history:
                    rec = r if isinstance(r, CorrectionRecord) else CorrectionRecord(**r)
                    changelog_entries.append(
                        f"- v{rec.round_index + 1}: {rec.input_text[:100]} ({rec.timestamp})"
                    )
                prompt_parts.append(f"## 变更历史（写入 CHANGELOG）\n" + "\n".join(changelog_entries))

            prompt = "\n\n".join(prompt_parts)
            output = await self._execute_agent_with_retry(
                self.doc_gen, state.task_id, state.requirement, prompt, NODE_DOC_PACKAGE,
            )
            if err := _check_empty_output(output.raw_json, "doc_gen_agent"):
                return err

            doc_output = output.raw_json

            # ── Phase 2: Delivery self-check + quality gate ──
            test_files = (state.unit_test_output or {}).get("tests", [])
            delivery_self_check = run_delivery_self_check(code_files, test_files, imports_list)
            quality_report, quality_score = quality_gate(
                doc_output, imports_list, ast_routes, state, delivery_self_check,
            )

            # ── Phase 3: Package into versioned zip ──
            task_id = state.task_id
            export_dir = os.path.join(os.getcwd(), "exports", task_id, f"v{version}")
            os.makedirs(export_dir, exist_ok=True)

            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
                # 1. Planning
                if state.planning_output:
                    zf.writestr(f"{task_id}/v{version}/docs/01_planning.md", fmt_plan_md(state.planning_output))

                # 2. Code files
                if state.code_dev_output:
                    for f in code_files:
                        path = f.get("path", "untitled.py")
                        zf.writestr(f"{task_id}/v{version}/code/{path}", f.get("content", ""))

                # 3. Test files
                if state.unit_test_output:
                    for t in state.unit_test_output.get("tests", []):
                        path = t.get("path", "test_untitled.py")
                        zf.writestr(f"{task_id}/v{version}/tests/{path}", t.get("content", ""))
                    zf.writestr(
                        f"{task_id}/v{version}/tests/coverage_report.txt",
                        f"预估覆盖率: {state.unit_test_output.get('coverage_estimate', 0):.0%}",
                    )

                # 4. Scan report
                if state.static_scan_output:
                    zf.writestr(f"{task_id}/v{version}/reports/scan_report.md", fmt_scan_md(state.static_scan_output))

                # 5. Review report
                if state.code_review_output:
                    zf.writestr(f"{task_id}/v{version}/reports/review_report.md", fmt_review_md(state.code_review_output))

                # 6. Smart-layered documentation from LLM
                if doc_output:
                    readme_content, api_content, advanced_content = split_doc_sections(doc_output)
                    if readme_content:
                        zf.writestr(f"{task_id}/v{version}/README.md", readme_content)
                    if api_content:
                        zf.writestr(f"{task_id}/v{version}/docs/API.md", api_content)
                    if advanced_content:
                        zf.writestr(f"{task_id}/v{version}/docs/ADVANCED.md", advanced_content)

                # 7. Arbitration record
                if state.arbitration_report:
                    zf.writestr(f"{task_id}/v{version}/reports/arbitration.json",
                                json.dumps(state.arbitration_report, indent=2, ensure_ascii=False))

                # 8. Dependencies & runtime files
                zf.writestr(f"{task_id}/v{version}/requirements.txt", generate_requirements_txt(imports_list))
                zf.writestr(f"{task_id}/v{version}/Makefile", generate_makefile(state))
                zf.writestr(f"{task_id}/v{version}/Dockerfile", generate_dockerfile(state, imports_list))

                # 9. Quality report
                zf.writestr(f"{task_id}/v{version}/reports/quality_report.md", quality_report)
                zf.writestr(
                    f"{task_id}/v{version}/reports/delivery_self_check.md",
                    fmt_delivery_self_check_md(delivery_self_check),
                )

                # 10. Overview README with quality scores
                zf.writestr(f"{task_id}/v{version}/OVERVIEW.md", fmt_overview_readme(state, version, quality_report))

                # 11. CHANGELOG
                if state.correction_history:
                    zf.writestr(f"{task_id}/v{version}/CHANGELOG.md", generate_changelog(state, CorrectionRecord))

            # Write zip to disk
            zip_path = os.path.join(os.getcwd(), "exports", f"{task_id}_v{version}.zip")
            with open(zip_path, "wb") as f:
                f.write(zip_buf.getvalue())

            # Also save latest symlink path
            latest_path = os.path.join(os.getcwd(), "exports", f"{task_id}.zip")
            with open(latest_path, "wb") as f:
                f.write(zip_buf.getvalue())

            # RAG auto-indexing: ingest generated code into knowledge base (gated by quality)
            await self._rag_index_artifacts(task_id, code_files, quality_score)

            return {
                "doc_gen_output": doc_output,
                "delivery_self_check": delivery_self_check,
                "package_zip_path": zip_path,
                "package_version": version,
                "quality_score": quality_score,
                "current_stage": "completed",
                "completed": True,
                "node_timings": {**state.node_timings, NODE_DOC_PACKAGE: round(time.time() - t0, 3)},
            }
        except Exception as exc:
            return _error_result(exc, NODE_DOC_PACKAGE)

    async def _node_correction(self, state: GlobalState) -> dict:
        waiting = state.correction_input is None and state.hitl_input is None

        result: dict = {
            "correction_active": waiting,
            "current_stage": "correction_waiting" if waiting else "correction_resolved",
        }

        if not waiting:
            # Just resumed — take pre-correction snapshot on first correction round
            if not state.correction_snapshot:
                result["correction_snapshot"] = self._take_snapshot(state)

            # Parse structured instruction, preserving API-provided fix_type/fix_scope.
            instr = self._resolve_correction_instruction(state)
            result["correction_instruction"] = instr.model_dump()
            result["fix_scope"] = instr.fix_scope.value

            # Fast-track: doc_only / config auto-confirm and go straight to doc_package
            if instr.fix_scope in (FixScope.DOC_ONLY, FixScope.CONFIG):
                result["correction_confirmed"] = True

            # Build and append correction record
            record = CorrectionRecord(
                round_index=len(state.correction_history),
                input_text=state.correction_input or "",
                instruction=instr,
                timestamp=time.strftime("%Y-%m-%dT%H:%M:%S"),
                correction_snapshot_before=state.correction_snapshot,
            )
            history = list(state.correction_history) + [record]
            result["correction_history"] = [r.model_dump() if isinstance(r, CorrectionRecord) else r for r in history]

            # On confirmation: finalize the last history record with "after" snapshot
            if state.correction_confirmed and history:
                last = history[-1]
                last.correction_snapshot_after = self._take_snapshot(state)
                last.diff_summary = self._compute_diff_summary(
                    last.correction_snapshot_before,
                    last.correction_snapshot_after,
                )
                result["correction_history"] = [r.model_dump() if isinstance(r, CorrectionRecord) else r for r in history]
                # Clear snapshot for next potential cycle
                result["correction_snapshot"] = {}

        return result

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
            logger.debug(f"RAG indexing skipped for task {task_id}", exc_info=True)

    # ── Helpers ──

    async def _build_prompt(self, state: GlobalState, agent_role: str) -> str:
        prompt = f"任务需求：{state.requirement}"
        note = self._format_correction_note(state, agent_role)
        if note:
            prompt += f"\n\n{note}"
        if self.ctx:
            try:
                ctx_text = await self.ctx.build_prompt(agent_role, state.task_id)
                if ctx_text:
                    prompt = f"{ctx_text}\n\n---\n\n{prompt}"
            except Exception:
                pass
        return prompt

    # ── Test results formatting ──

    @staticmethod
    def _fmt_test_results(state: GlobalState) -> str:
        """Format test execution results for injection into downstream prompts."""
        tr = state.test_results
        if not tr:
            return ""
        if tr.get("skipped"):
            return f"\n\n[测试执行] {tr.get('reason', 'pytest 未安装，测试未实际运行')}"
        if tr.get("mock"):
            return "\n\n[测试执行] Mock 模式 — 测试模拟全部通过"
        status = "✅ 全部通过" if tr.get("all_passed") else f"❌ {tr.get('failed', 0)} 失败, {tr.get('errors', 0)} 错误"
        lines = [
            f"\n\n[测试执行结果] {status}",
            f"通过: {tr.get('passed', 0)} | 失败: {tr.get('failed', 0)} | 错误: {tr.get('errors', 0)} | 总计: {tr.get('total', 0)}",
        ]
        failures = tr.get("failures", [])
        if failures:
            lines.append("\n失败详情（前 3 条）:")
            for i, fb in enumerate(failures[:3], 1):
                lines.append(f"\n--- 失败 {i} ---\n{fb[:600]}")
        return "\n".join(lines)

    # ── LLM retry wrapper ──

    async def _execute_agent_with_retry(self, agent, task_id: str, requirement: str, prompt: str, node_name: str, max_retries: int = 3):
        """Execute an agent with retry on transient LLM errors and role-specific self-check failures."""
        last_error = None
        current_prompt = prompt
        for attempt in range(max_retries):
            try:
                output = await agent.execute(task_id=task_id, task_requirement=requirement, prompt=current_prompt)
                check = check_agent_output(agent.role, output.raw_json)
                if check.passed:
                    return output
                last_error = RuntimeError(f"{agent.role} 输出自检失败：{'; '.join(check.issues[:5])}")
                if check.retryable and attempt < max_retries - 1:
                    logger.warning(
                        "%s: agent self-check failed, retry %s/%s: %s",
                        node_name,
                        attempt + 1,
                        max_retries,
                        "; ".join(check.issues[:5]),
                    )
                    current_prompt = self._append_agent_self_check_feedback(prompt, check.feedback())
                    continue
                break
            except Exception as exc:
                last_error = exc
                err_info = _classify_error(exc, node_name)
                code = err_info.get("code", "")
                if code in ("LLM_RATE_LIMIT", "LLM_SERVER_ERROR", "LLM_TIMEOUT", "LLM_CONNECTION_ERROR"):
                    if attempt < max_retries - 1:
                        wait = 2 ** attempt
                        logger.warning(f"{node_name}: {code}, retry {attempt+1}/{max_retries} in {wait}s")
                        await asyncio.sleep(wait)
                        continue
                break
        raise last_error

    @staticmethod
    def _append_agent_self_check_feedback(prompt: str, feedback: str) -> str:
        if not feedback:
            return prompt
        return f"{prompt}\n\n## Agent 输出自检反馈\n{feedback}"

    # ── Correction helpers ──

    @staticmethod
    def _parse_correction_instruction(text: str) -> CorrectionInstruction:
        """Parse free-text or JSON correction input into a structured instruction."""
        text = text.strip()
        if not text:
            return CorrectionInstruction()
        # Try JSON first
        if text.startswith("{"):
            try:
                data = json.loads(text)
                return CorrectionInstruction(**data)
            except Exception:
                pass
        # Heuristic parsing from free text
        ft = FixType.GENERAL
        lower = text.lower()
        for keyword, fix_type in [
            ("sql注入", FixType.SECURITY), ("xss", FixType.SECURITY), ("安全", FixType.SECURITY),
            ("漏洞", FixType.SECURITY), ("注入", FixType.SECURITY), ("csrf", FixType.SECURITY),
            ("覆盖率", FixType.COVERAGE), ("测试", FixType.COVERAGE), ("coverage", FixType.COVERAGE),
            ("边界", FixType.COVERAGE),
            ("逻辑", FixType.LOGIC), ("算法", FixType.LOGIC), ("流程", FixType.LOGIC),
            ("风格", FixType.STYLE), ("命名", FixType.STYLE), ("格式", FixType.STYLE),
            ("性能", FixType.PERFORMANCE), ("优化", FixType.PERFORMANCE), ("效率", FixType.PERFORMANCE),
        ]:
            if keyword in lower:
                ft = fix_type
                break
        priority = "high" if any(k in lower for k in ["严重", "critical", "urgent"]) else "medium"
        return CorrectionInstruction(
            fix_type=ft,
            instruction=text,
            priority=priority,
        )

    @staticmethod
    def _coerce_correction_instruction(value) -> CorrectionInstruction:
        """Normalize a stored correction instruction from dict/model/empty values."""
        if isinstance(value, CorrectionInstruction):
            return value
        if isinstance(value, dict):
            try:
                return CorrectionInstruction(**value)
            except Exception:
                return CorrectionInstruction()
        return CorrectionInstruction()

    def _resolve_correction_instruction(self, state: GlobalState) -> CorrectionInstruction:
        """Merge free-text parsing with explicit UI/API correction fields."""
        parsed = self._parse_correction_instruction(state.correction_input or state.hitl_input or "")
        explicit = self._coerce_correction_instruction(state.correction_instruction)

        if explicit.fix_type != FixType.GENERAL or parsed.fix_type == FixType.GENERAL:
            parsed.fix_type = explicit.fix_type
        if explicit.target_file:
            parsed.target_file = explicit.target_file
        if explicit.target_line is not None:
            parsed.target_line = explicit.target_line
        parsed.action = explicit.action
        if explicit.priority != "medium" or parsed.priority == "medium":
            parsed.priority = explicit.priority
        parsed.fix_scope = state.fix_scope if isinstance(state.fix_scope, FixScope) else FixScope(state.fix_scope)
        if not parsed.instruction and explicit.instruction:
            parsed.instruction = explicit.instruction
        return parsed

    @staticmethod
    def _target_agent_roles(instruction: CorrectionInstruction) -> list[str]:
        """Return the agent roles that should receive this correction."""
        return FIX_TYPE_INJECTION_TARGETS.get(instruction.fix_type, FIX_TYPE_INJECTION_TARGETS[FixType.GENERAL])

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

    # ── Sequential code generation helpers ──

    @staticmethod
    def _init_completed_cache(plan: dict) -> dict[str, dict]:
        """Build a lookup cache: task_id → {symbols, files, snippets}."""
        cache: dict[str, dict] = {}
        for t in plan.get("sub_tasks", []):
            cache[t.get("task_id", "?")] = {
                "symbols": list(t.get("key_symbols", []) or []),
                "files": (t.get("files_to_create", []) or []) + (t.get("files_to_modify", []) or []),
                "snippets": [],
            }
        return cache

    @staticmethod
    def _deps_summary(completed: dict, dep_ids: list) -> str:
        """Build a compact summary of already-completed dependency tasks."""
        if not dep_ids or not completed:
            return "（无前置依赖）"
        lines = []
        for did in dep_ids:
            info = completed.get(did, {})
            files = info.get("files", [])
            symbols = info.get("symbols", [])
            snippets = info.get("snippets", [])
            lines.append(f"### 已完成任务 {did}")
            if files:
                lines.append(f"文件: {', '.join(files)}")
            if symbols:
                lines.append(f"已定义符号: {', '.join(symbols)}")
            if snippets:
                for s in snippets[-3:]:  # Last 3 snippets only
                    lines.append(f"```python\n{s[:600]}\n```")
            lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _update_completed_cache(completed: dict, task_files: list, task_id: str) -> None:
        """Record generated files into the cache for downstream tasks."""
        if task_id not in completed:
            return
        for f in task_files:
            content = f.get("content", "")
            completed[task_id]["snippets"].append(
                f"{f.get('path', '')}:\n{content[:1000]}"
            )

    @staticmethod
    def _build_task_prompt(task: dict, deps_summary: str, requirement: str) -> str:
        """Build a single-task prompt for the code dev agent."""
        tid = task.get("task_id", "?")
        phase = task.get("phase", "")
        description = task.get("description", "")
        acceptance = task.get("acceptance", "")
        files = (task.get("files_to_create", []) or []) + (task.get("files_to_modify", []) or [])
        symbols = task.get("key_symbols", [])

        lines = [
            f"## 当前任务：{tid} - {phase}",
            "",
            description,
            "",
            f"验收标准：{acceptance}",
            f"需要创建的文件：{', '.join(files) if files else '见描述'}",
            f"需要声明的符号：{', '.join(symbols) if symbols else '见描述'}",
            "",
            f"## 已完成代码摘要",
            deps_summary,
            f"## 原始需求",
            requirement,
        ]
        return "\n".join(lines)

    async def _self_debug_file(self, content: str, error_msg: str, task_id: str) -> str | None:
        """Retry a single file with syntax error context."""
        try:
            prompt = (
                "以下 Python 代码有语法错误，请修复后只输出修复后的完整代码。\n\n"
                f"语法错误：{error_msg}\n\n"
                f"原始代码：\n```python\n{content}\n```\n\n"
                "只输出修复后的 Python 代码，不要包含任何解释。"
            )
            output = await self._execute_agent_with_retry(
                self.code_dev, task_id, "fix syntax error", prompt, "self_debug", max_retries=1,
            )
            if output and output.raw_json:
                # Try extracting from files or raw text
                files = output.raw_json.get("files", [])
                if files:
                    return files[0].get("content", None)
                raw = output.raw_json.get("raw", "")
                if raw:
                    return raw
        except Exception:
            pass
        return None

    def _collect_outputs(self, state: GlobalState) -> list:
        from app.agents.base import AgentOutput

        outputs = []
        role_map = [
            ("planning_agent", state.planning_output),
            ("code_dev_agent", state.code_dev_output),
            ("unit_test_agent", state.unit_test_output),
            ("static_scan_agent", state.static_scan_output),
            ("code_review_agent", state.code_review_output),
        ]
        for role, data in role_map:
            if data:
                outputs.append(AgentOutput(
                    agent_role=role,
                    output_content=data,
                    confidence=state.agent_confidences.get(role, 0.7),
                    raw_json=data,
                ))
        return outputs

    def _fmt_plan(self, state: GlobalState) -> str:
        data = state.planning_output or {}
        subs = data.get("sub_tasks", [])
        if not subs:
            return str(data)[:2000]
        lines = []
        lines.append(f"## 架构说明\n{data.get('architecture_notes', 'N/A')}")
        lines.append(f"\n## 数据模型")
        for m in data.get("data_models", []):
            lines.append(f"- {m}")
        lines.append(f"\n## API 端点")
        for e in data.get("api_endpoints", []):
            lines.append(f"- {e}")
        lines.append(f"\n## 子任务清单 ({len(subs)} 项)")
        for s in subs:
            deps = s.get("dependencies", [])
            dep_str = f" [依赖: {', '.join(deps)}]" if deps else ""
            files = (s.get("files_to_create", []) or []) + (s.get("files_to_modify", []) or [])
            symbols = s.get("key_symbols", [])
            lines.append(f"\n### {s.get('task_id', '?')} [{s.get('phase', '')}]{dep_str}")
            lines.append(f"  {s.get('description', '')}")
            lines.append(f"  文件: {', '.join(files) if files else 'N/A'}")
            lines.append(f"  符号: {', '.join(symbols) if symbols else 'N/A'}")
            lines.append(f"  验收: {s.get('acceptance', 'N/A')}")
        return "\n".join(lines)[:5000]

    @staticmethod
    def _fmt_acceptance(state: GlobalState) -> str:
        """Extract acceptance criteria from planning output for test generation."""
        data = state.planning_output or {}
        subs = data.get("sub_tasks", [])
        if not subs:
            return "（无验收标准）"
        lines = []
        for s in subs:
            tid = s.get("task_id", "?")
            phase = s.get("phase", "")
            acceptance = s.get("acceptance", "")
            if acceptance:
                lines.append(f"- [{tid}] {phase}: {acceptance}")
        return "\n".join(lines) if lines else "（无验收标准）"

    # ── Test sandbox execution ──

    @staticmethod
    def _run_pytest_sandbox(code_files: list[dict], test_files: list[dict]) -> dict:
        """Execute pytest on generated code + tests in a sandbox temp directory."""
        try:
            with tempfile.TemporaryDirectory(prefix="pytest_sandbox_") as work_dir:
                write_generated_files(work_dir, code_files, "untitled.py")
                write_generated_files(work_dir, test_files, "test_untitled.py")
                # Run pytest
                result = subprocess.run(
                    [sys.executable, "-m", "pytest", work_dir, "-q", "--tb=short"],
                    capture_output=True, text=True, timeout=60, cwd=work_dir,
                )
                stdout = result.stdout
                passed = failed = errors = 0
                m = re.search(r"(\d+)\s+passed", stdout)
                if m:
                    passed = int(m.group(1))
                m = re.search(r"(\d+)\s+failed", stdout)
                if m:
                    failed = int(m.group(1))
                m = re.search(r"(\d+)\s+error", stdout.strip().split("\n")[-1] if stdout.strip() else "")
                if not m:
                    m = re.search(r"(\d+)\s+errors", stdout)
                if m:
                    errors = int(m.group(1))
                # Extract failure details (first 3)
                failures = []
                failure_blocks = re.split(r"_{10,}", stdout)
                for block in failure_blocks[1:]:
                    if "FAILED" in block or "ERROR" in block:
                        failures.append(block.strip()[:600])
                    if len(failures) >= 3:
                        break
                return {
                    "passed": passed,
                    "failed": failed,
                    "errors": errors,
                    "total": passed + failed + errors,
                    "exit_code": result.returncode,
                    "summary": stdout[-800:] if len(stdout) > 800 else stdout,
                    "failures": failures,
                    "all_passed": failed == 0 and errors == 0 and passed > 0,
                }
        except FileNotFoundError:
            return {"passed": 0, "failed": 0, "errors": 0, "total": 0, "skipped": True, "reason": "pytest 未安装，跳过沙箱执行", "all_passed": False}
        except Exception as exc:
            return {"passed": 0, "failed": 0, "errors": 1, "total": 0, "error": str(exc)[:300], "all_passed": False}

    # ── Tool runner helpers (P0: hybrid static scan) ──

    @staticmethod
    def _write_code_to_temp_dir(state: GlobalState, work_dir: str) -> list[str]:
        """Write all code_dev files to a temp dir, preserving relative paths. Returns file paths."""
        data = state.code_dev_output or {}
        files = data.get("files", [])
        written = []
        for f in files:
            path = f.get("path", "untitled.py")
            content = f.get("content", "")
            full = os.path.join(work_dir, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(content)
            written.append(full)
        return written

    @staticmethod
    def _run_ruff(work_dir: str) -> str:
        """Run ruff check on the work directory, return stdout."""
        try:
            result = subprocess.run(
                ["ruff", "check", work_dir],
                capture_output=True, text=True, timeout=30,
            )
            out = result.stdout.strip()
            return out or "ruff check: 未发现问题"
        except FileNotFoundError:
            return "ruff 未安装，跳过工具扫描"
        except Exception as exc:
            return f"ruff 执行失败: {exc}"

    @staticmethod
    def _run_bandit(work_dir: str) -> str:
        """Run bandit security scan on the work directory, return stdout."""
        try:
            result = subprocess.run(
                ["bandit", "-r", work_dir, "-f", "txt", "-q"],
                capture_output=True, text=True, timeout=60,
            )
            out = result.stdout.strip()
            return out or "bandit: 未发现问题"
        except FileNotFoundError:
            return "bandit 未安装，跳过工具扫描"
        except Exception as exc:
            return f"bandit 执行失败: {exc}"

    @staticmethod
    def _fmt_tool_results(tool_output: dict | None) -> str:
        """Format tool scan results (ruff + bandit) for injection into static scan prompt."""
        if not tool_output:
            return "（未运行外部工具扫描，本次结果由 LLM 预测）"
        parts = []
        ruff = tool_output.get("ruff", "")
        bandit = tool_output.get("bandit", "")
        if ruff:
            parts.append(f"### ruff check\n```\n{ruff[:3000]}\n```")
        if bandit:
            parts.append(f"### bandit\n```\n{bandit[:3000]}\n```")
        return "\n\n".join(parts) if parts else "（未运行外部工具扫描，本次结果由 LLM 预测）"

    def _fmt_code(self, state: GlobalState, delta_only: bool = False) -> str:
        data = state.code_dev_output or {}
        files = data.get("files", [])
        if not files:
            return str(data)[:3000]

        if delta_only:
            prev_data = state.code_dev_output_prev or {}
            prev_map = {f.get("path", ""): f.get("content", "") for f in prev_data.get("files", [])}
            changed = [f for f in files if f.get("path") not in prev_map or f.get("content") != prev_map.get(f.get("path"))]
            if not changed:
                return "（本轮无文件变更，基于上一轮扫描结果）"
            files = changed

        parts = []
        for f in files:
            parts.append(f"// {f.get('path', '')}\n{f.get('content', '')}")
        return "\n\n".join(parts)[:4000]

    def _fmt_scan(self, state: GlobalState) -> str:
        data = state.static_scan_output or {}
        issues = data.get("issues", [])
        if not issues:
            return data.get("summary", str(data))[:1000]
        lines = [data.get("summary", "")]
        for i in issues:
            lines.append(f"  [{i.get('severity', '')}] {i.get('file', '')}:{i.get('line', '')} — {i.get('message', '')}")
        return "\n".join(lines)[:2000]

    def _fmt_review(self, state: GlobalState) -> str:
        data = state.code_review_output or {}
        reviews = data.get("reviews", [])
        must_fix = data.get("must_fix", [])
        lines = [f"总评分: {data.get('overall_score', 'N/A')}"]
        if must_fix:
            lines.append(f"\n必修复项 ({len(must_fix)}):")
            for m in must_fix:
                line_info = f":{m.get('line', '')}" if m.get('line') else ""
                lines.append(f"  [{m.get('level', 'high')}] {m.get('file', '')}{line_info} — {m.get('reason', '')}")
        if reviews:
            lines.append(f"\n评审意见 ({len(reviews)}):")
            for r in reviews:
                line_info = f":{r.get('line', '')}" if r.get('line') else ""
                lines.append(f"  [{r.get('dimension', '')}] {r.get('level', '')}:{line_info} {r.get('comment', '')}")
                sug = r.get('suggestion', '')
                if sug:
                    lines.append(f"    建议: {sug}")
        if not reviews and not must_fix:
            lines.append("（无评审意见）")
        return "\n".join(lines)[:3000]

    # ── Run ──

    async def run(self, task_id: str, requirement: str, config_override: dict | None = None, mock_mode: str = "off") -> GlobalState:
        graph = self.build()
        initial = GlobalState(
            task_id=task_id,
            requirement=requirement,
            model_config_override=config_override,
            mock_mode=mock_mode,
            current_stage="planning",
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

            return final_state
        except Exception as exc:
            if self.episode_store and episode_id:
                await self.episode_store.mark_failed(episode_id, str(exc), _classify_error(exc, "orchestrator"))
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
        graph = self.build()
        current = await self.get_or_recover_state(task_id)
        if current is None:
            raise RuntimeError(f"No checkpoint or episode found for task {task_id}")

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
        instr = self._parse_correction_instruction(correction_input)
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
                await self.episode_store.mark_failed(episode_id, str(exc), _classify_error(exc, "orchestrator"))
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
            state_dict = await self.episode_store.to_state_dict(episode)
            return GlobalState(**state_dict)
        except Exception:
            logger.debug(f"Episode recovery failed for task {task_id}", exc_info=True)
            return None

    def reset(self):
        self.arbitration.clear_history()
        self.trust_scores = {
            role: TrustScore(role) for role in self.trust_scores
        }
        # Never reset _graph or _checkpointer — doing so loses all previous
        # task states. Each pipeline run uses a unique thread_id (task_id)
        # so checkpoints are isolated without needing a fresh MemorySaver.

