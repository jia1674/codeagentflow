from __future__ import annotations

import asyncio
import ast
import io
import json
import logging
import os
import re
import subprocess
import tempfile
import time
import zipfile
from typing import Any, Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from app.agents.arbitration import (
    ArbitrationAgent,
    ConflictReport,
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
from app.core.event_bus import event_bus
from app.orchestration.state import (
    CorrectionInstruction,
    CorrectionRecord,
    FixScope,
    FixType,
    FIX_TYPE_INJECTION_TARGETS,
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
    if raw_json == {} or raw_json is None:
        msg = f"{agent_role} 返回空结果，LLM 调用可能失败（检查 API Key 或模型配置）"
        return _error_result(RuntimeError(msg), agent_role)
    return None


class AgentOrchestrator:
    """Builds and runs the LangGraph state graph for the 7-agent pipeline."""

    def __init__(self, llm_manager=None, observer=None, context_manager=None):
        self.llm = llm_manager
        self.obs = observer
        self.ctx = context_manager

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
        # FULL / TEST_ONLY both go through unit_test (scope distinction via prompt injection)
        return "to_unit_test"

    # ── Node implementations ──

    async def _node_planning(self, state: GlobalState) -> dict:
        if state.error and state.completed:
            return {"current_stage": "planning"}
        t0 = time.time()
        try:
            prompt = await self._build_prompt(state, "planning_agent")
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
            if state.correction_snapshot:
                current_snapshot = self._take_snapshot(state)
                diff = self._compute_diff_summary(state.correction_snapshot, current_snapshot)
                correction_verification = f"\n\n[修正效果验证] {diff}"
                if "未变化" in diff and state.fix_count > 0:
                    correction_verification += "\n⚠️ 代码未发生变更，修正可能未生效"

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
            imports_list = self._extract_imports(code_files)
            ast_routes = self._extract_fastapi_routes(code_files)
            pydantic_models = self._extract_pydantic_models(code_files)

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

            # ── Phase 2: Quality gate ──
            quality_report = self._quality_gate(doc_output, imports_list, ast_routes, state)

            # ── Phase 3: Package into versioned zip ──
            task_id = state.task_id
            export_dir = os.path.join(os.getcwd(), "exports", task_id, f"v{version}")
            os.makedirs(export_dir, exist_ok=True)

            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
                # 1. Planning
                if state.planning_output:
                    zf.writestr(f"{task_id}/v{version}/docs/01_planning.md", self._fmt_plan_md(state.planning_output))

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
                    zf.writestr(f"{task_id}/v{version}/reports/scan_report.md", self._fmt_scan_md(state.static_scan_output))

                # 5. Review report
                if state.code_review_output:
                    zf.writestr(f"{task_id}/v{version}/reports/review_report.md", self._fmt_review_md(state.code_review_output))

                # 6. Smart-layered documentation from LLM
                if doc_output:
                    readme_content, api_content, advanced_content = self._split_doc_sections(doc_output)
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
                if imports_list:
                    zf.writestr(f"{task_id}/v{version}/requirements.txt", self._generate_requirements_txt(imports_list))
                zf.writestr(f"{task_id}/v{version}/Makefile", self._generate_makefile(state))
                zf.writestr(f"{task_id}/v{version}/Dockerfile", self._generate_dockerfile(state, imports_list))

                # 9. Quality report
                zf.writestr(f"{task_id}/v{version}/reports/quality_report.md", quality_report)

                # 10. Overview README with quality scores
                zf.writestr(f"{task_id}/v{version}/OVERVIEW.md", self._fmt_overview_readme(state, version, quality_report))

                # 11. CHANGELOG
                if state.correction_history:
                    zf.writestr(f"{task_id}/v{version}/CHANGELOG.md", self._generate_changelog(state))

            # Write zip to disk
            zip_path = os.path.join(os.getcwd(), "exports", f"{task_id}_v{version}.zip")
            with open(zip_path, "wb") as f:
                f.write(zip_buf.getvalue())

            # Also save latest symlink path
            latest_path = os.path.join(os.getcwd(), "exports", f"{task_id}.zip")
            with open(latest_path, "wb") as f:
                f.write(zip_buf.getvalue())

            return {
                "doc_gen_output": doc_output,
                "package_zip_path": zip_path,
                "package_version": version,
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

            # Parse structured instruction
            instr = self._parse_correction_instruction(state.correction_input or state.hitl_input or "")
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
        """Execute an agent with retry on transient LLM errors (429, 503, timeout)."""
        last_error = None
        for attempt in range(max_retries):
            try:
                return await agent.execute(task_id=task_id, task_requirement=requirement, prompt=prompt)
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
    def _target_agent_roles(instruction: CorrectionInstruction) -> list[str]:
        """Return the agent roles that should receive this correction."""
        return FIX_TYPE_INJECTION_TARGETS.get(instruction.fix_type, FIX_TYPE_INJECTION_TARGETS[FixType.GENERAL])

    def _format_correction_note(self, state: GlobalState, agent_role: str) -> str:
        """Build a correction note only if this agent_role is a target for the current fix_type."""
        text = state.correction_input or state.hitl_input
        if not text:
            return ""
        instr_raw = state.correction_instruction
        if isinstance(instr_raw, dict):
            fix_type = FixType(instr_raw.get("fix_type", "general"))
            targets = FIX_TYPE_INJECTION_TARGETS.get(fix_type, FIX_TYPE_INJECTION_TARGETS[FixType.GENERAL])
        else:
            fix_type = instr_raw.fix_type
            targets = self._target_agent_roles(instr_raw)
        if fix_type != FixType.GENERAL and agent_role not in targets:
            return ""
        fix_label = fix_type.value if isinstance(fix_type, FixType) else str(fix_type)
        history_note = ""
        if len(state.correction_history) >= 2:
            prev = state.correction_history[-2]
            prev_text = getattr(prev, "input_text", "") or prev.get("input_text", "")
            if prev_text:
                history_note = f"\n[历史修正] 上轮修正: {prev_text[:200]}"
        return f"[修正指令 · {fix_label}] {text}{history_note}"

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
                # Write code files
                for f in code_files:
                    path = f.get("path", "untitled.py")
                    content = f.get("content", "")
                    full = os.path.join(work_dir, path)
                    os.makedirs(os.path.dirname(full), exist_ok=True)
                    with open(full, "w", encoding="utf-8") as fh:
                        fh.write(content)
                # Write test files
                for t in test_files:
                    path = t.get("path", "test_untitled.py")
                    content = t.get("content", "")
                    full = os.path.join(work_dir, path)
                    os.makedirs(os.path.dirname(full), exist_ok=True)
                    with open(full, "w", encoding="utf-8") as fh:
                        fh.write(content)
                # Run pytest
                result = subprocess.run(
                    ["pytest", work_dir, "-q", "--tb=short"],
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

    # ── Deliverable formatters for packaging ──

    @staticmethod
    def _fmt_plan_md(data: dict) -> str:
        lines = ["# 规划文档\n"]
        lines.append(f"## 架构说明\n{data.get('architecture_notes', 'N/A')}\n")
        lines.append("## 技术栈\n{}\n".format(data.get("tech_stack_guess", "N/A")))
        lines.append("## 数据模型")
        for m in data.get("data_models", []):
            lines.append(f"- {m}")
        lines.append("")
        lines.append("## API 端点")
        for e in data.get("api_endpoints", []):
            lines.append(f"- {e}")
        lines.append("")
        lines.append(f"## 风险提示\n{data.get('risk_notes', '无')}\n")
        lines.append("## 子任务详情\n")
        for t in data.get("sub_tasks", []):
            deps = t.get("dependencies", [])
            dep_str = f" (依赖: {', '.join(deps)})" if deps else ""
            lines.append(f"### {t.get('task_id', '?')} — {t.get('phase', '')}{dep_str}")
            lines.append(f"\n**描述**: {t.get('description', '')}\n")
            lines.append(f"**创建文件**: {', '.join(t.get('files_to_create', [])) if t.get('files_to_create') else '无'}")
            lines.append(f"**修改文件**: {', '.join(t.get('files_to_modify', [])) if t.get('files_to_modify') else '无'}")
            lines.append(f"**关键符号**: {', '.join(t.get('key_symbols', [])) if t.get('key_symbols') else '无'}")
            lines.append(f"**验收标准**: {t.get('acceptance', 'N/A')}")
            lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _fmt_scan_md(data: dict) -> str:
        lines = ["# 静态扫描报告\n", data.get("summary", ""), ""]
        for i in data.get("issues", []):
            lines.append(f"- [{i.get('severity', '').upper()}] `{i.get('file', '')}:{i.get('line', '')}` — {i.get('rule', '')}: {i.get('message', '')}")
        if not data.get("issues"):
            lines.append("未发现问题。")
        return "\n".join(lines)

    @staticmethod
    def _fmt_review_md(data: dict) -> str:
        lines = [f"# 代码评审报告\n\n总评分: {data.get('overall_score', 'N/A')}\n"]
        for r in data.get("reviews", []):
            lines.append(f"## {r.get('dimension', '')} ({r.get('level', '')})")
            lines.append(r.get('comment', ''))
            lines.append("")
        must_fix = data.get("must_fix", [])
        if must_fix:
            lines.append("## 必须修复\n")
            for m in must_fix:
                lines.append(f"- `{m.get('file', '')}`: {m.get('reason', '')}")
        return "\n".join(lines)

    @staticmethod
    def _fmt_doc_md(data: dict) -> str:
        lines = ["# 技术文档\n"]
        sections = data.get("sections", [data]) if not isinstance(data, dict) else data.get("sections", None)
        if sections:
            for s in sections:
                lines.append(f"## {s.get('title', s.get('heading', ''))}")
                lines.append(s.get('content', s.get('body', '')))
                lines.append("")
        else:
            for k, v in data.items():
                if k in ("confidence", "sections"):
                    continue
                lines.append(f"## {k}")
                lines.append(str(v)[:2000])
                lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _fmt_overview_readme(state, version: int = 1, quality_report: str = "") -> str:
        lines = [
            f"# {state.task_id} v{version} — 交付物总览",
            "",
            f"**原始需求**: {state.requirement}",
            f"**流水线状态**: {'通过' if state.completed else '中断/异常'}",
            f"**修复次数**: {state.fix_count}",
            f"**交付版本**: v{version}",
            "",
            "## 产出物清单",
            "",
            "| 阶段 | 产出 |",
            "|------|------|",
        ]
        if state.planning_output:
            lines.append("| 📋 规划 | docs/01_planning.md |")
        if state.code_dev_output:
            lines.append("| 💻 代码 | code/*.py |")
        if state.unit_test_output:
            lines.append("| 🧪 测试 | tests/*.py |")
        if state.static_scan_output:
            lines.append("| 🔍 扫描 | reports/scan_report.md |")
        if state.code_review_output:
            lines.append("| 👀 评审 | reports/review_report.md |")
        if state.doc_gen_output:
            lines.append("| 📝 文档 | README.md, docs/API.md, docs/ADVANCED.md |")
        if state.arbitration_report:
            lines.append("| ⚖️ 仲裁 | reports/arbitration.json |")
        lines.append("| 📦 依赖 | requirements.txt |")
        lines.append("| 🔧 工具 | Makefile, Dockerfile |")

        lines.append("")
        lines.append("## 目录结构")
        lines.append("```")
        lines.append(f"{state.task_id}/v{version}/")
        lines.append("├── README.md")
        lines.append("├── OVERVIEW.md")
        lines.append("├── CHANGELOG.md")
        lines.append("├── requirements.txt")
        lines.append("├── Makefile")
        lines.append("├── Dockerfile")
        lines.append("├── code/")
        if state.code_dev_output:
            for f in state.code_dev_output.get("files", []):
                lines.append(f"│   ├── {f.get('path', 'untitled.py')}")
        lines.append("├── tests/")
        if state.unit_test_output:
            tests = state.unit_test_output.get("tests", [])
            for t in tests:
                lines.append(f"│   ├── {t.get('path', 'test_untitled.py')}")
            lines.append("│   ├── coverage_report.txt")
        lines.append("├── docs/")
        if state.planning_output:
            lines.append("│   ├── 01_planning.md")
        lines.append("│   ├── API.md")
        lines.append("│   ├── ADVANCED.md")
        lines.append("└── reports/")
        if state.static_scan_output:
            lines.append("    ├── scan_report.md")
        if state.code_review_output:
            lines.append("    ├── review_report.md")
        lines.append("    ├── arbitration.json")
        lines.append("    ├── quality_report.md")
        lines.append("```")
        if quality_report:
            lines.append(f"\n{quality_report}")
        return "\n".join(lines)

    # ── AST extraction helpers ──

    @staticmethod
    def _extract_imports(code_files: list[dict]) -> list[str]:
        """AST-parse all code files to extract third-party imports."""
        third_party = set()
        stdlib = {"os", "sys", "json", "re", "time", "datetime", "collections", "typing",
                  "abc", "functools", "itertools", "pathlib", "logging", "hashlib",
                  "subprocess", "tempfile", "io", "zipfile", "ast", "textwrap", "unittest",
                  "math", "random", "base64", "copy", "enum", "dataclasses", "asyncio",
                  "http", "urllib", "xml", "html", "csv", "argparse", "configparser",
                  "inspect", "operator", "types", "warnings"}
        for f in code_files:
            content = f.get("content", "")
            path = f.get("path", "")
            if not content:
                continue
            try:
                tree = ast.parse(content)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            pkg = alias.name.split(".")[0]
                            if pkg not in stdlib:
                                third_party.add(pkg)
                    elif isinstance(node, ast.ImportFrom):
                        if node.module:
                            pkg = node.module.split(".")[0]
                            if pkg not in stdlib:
                                third_party.add(pkg)
            except SyntaxError:
                continue
        return sorted(third_party)

    @staticmethod
    def _extract_fastapi_routes(code_files: list[dict]) -> list[dict]:
        """AST-parse code files to extract FastAPI route decorators."""
        routes = []
        http_methods = {"get", "post", "put", "delete", "patch", "options", "head"}
        for f in code_files:
            content = f.get("content", "")
            filepath = f.get("path", "")
            if not content:
                continue
            try:
                tree = ast.parse(content)
                for node in ast.walk(tree):
                    if isinstance(node, ast.AsyncFunctionDef) or isinstance(node, ast.FunctionDef):
                        for decorator in node.decorator_list:
                            method, route_path, router_name = AgentOrchestrator._parse_route_decorator(decorator, http_methods)
                            if method:
                                routes.append({
                                    "file": filepath,
                                    "handler": node.name,
                                    "method": method.upper(),
                                    "path": route_path,
                                    "router": router_name,
                                })
            except SyntaxError:
                continue
        return routes

    @staticmethod
    def _parse_route_decorator(decorator: ast.expr, http_methods: set) -> tuple[str | None, str, str]:
        """Parse a FastAPI route decorator: @app.get('/path'), @router.post('/path'), etc."""
        method = None
        route_path = "/"
        router_name = "app"
        if isinstance(decorator, ast.Call):
            if isinstance(decorator.func, ast.Attribute):
                method = decorator.func.attr if decorator.func.attr in http_methods else None
                if isinstance(decorator.func.value, ast.Name):
                    router_name = decorator.func.value.id
                elif isinstance(decorator.func.value, ast.Attribute):
                    router_name = decorator.func.value.attr
                if decorator.args:
                    first_arg = decorator.args[0]
                    if isinstance(first_arg, ast.Constant):
                        route_path = first_arg.value
        return method, route_path, router_name

    @staticmethod
    def _extract_pydantic_models(code_files: list[dict]) -> list[dict]:
        """AST-parse code files to extract Pydantic BaseModel subclasses."""
        models = []
        for f in code_files:
            content = f.get("content", "")
            filepath = f.get("path", "")
            if not content:
                continue
            try:
                tree = ast.parse(content)
                for node in ast.iter_child_nodes(tree):
                    if isinstance(node, ast.ClassDef):
                        for base in node.bases:
                            base_name = None
                            if isinstance(base, ast.Name):
                                base_name = base.id
                            elif isinstance(base, ast.Attribute):
                                base_name = base.attr
                            if base_name and base_name.lower() in ("basemodel", "baseconfig"):
                                fields = []
                                for item in node.body:
                                    if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                                        field_name = item.target.id
                                        type_str = "Any"
                                        if isinstance(item.annotation, ast.Name):
                                            type_str = item.annotation.id
                                        elif isinstance(item.annotation, ast.Subscript):
                                            type_str = ast.unparse(item.annotation)
                                        elif isinstance(item.annotation, ast.Constant):
                                            type_str = str(item.annotation.value)
                                        fields.append(f"{field_name}: {type_str}")
                                models.append({
                                    "name": node.name,
                                    "file": filepath,
                                    "fields": fields if fields else ["(inherited)"],
                                })
            except SyntaxError:
                continue
        return models

    # ── Runtime manifest generators ──

    @staticmethod
    def _generate_requirements_txt(imports: list[str]) -> str:
        """Generate requirements.txt from extracted imports."""
        # Known package-to-pip-name mappings
        mapping = {
            "fastapi": "fastapi>=0.110.0",
            "uvicorn": "uvicorn[standard]>=0.29.0",
            "sqlalchemy": "sqlalchemy>=2.0.0",
            "pydantic": "pydantic>=2.0.0",
            "httpx": "httpx>=0.27.0",
            "pytest": "pytest>=8.0.0",
            "requests": "requests>=2.31.0",
            "redis": "redis>=5.0.0",
            "celery": "celery>=5.3.0",
            "alembic": "alembic>=1.13.0",
            "jinja2": "jinja2>=3.1.0",
            "click": "click>=8.1.0",
            "numpy": "numpy>=1.26.0",
            "pandas": "pandas>=2.2.0",
            "pillow": "pillow>=10.0.0",
            "python-jose": "python-jose[cryptography]>=3.3.0",
            "passlib": "passlib[bcrypt]>=1.7.4",
            "bcrypt": "bcrypt>=4.0.0",
            "starlette": "starlette>=0.37.0",
            "websockets": "websockets>=12.0",
            "aiohttp": "aiohttp>=3.9.0",
            "motor": "motor>=3.3.0",
            "pymongo": "pymongo>=4.6.0",
            "psycopg2": "psycopg2-binary>=2.9.0",
            "asyncpg": "asyncpg>=0.29.0",
            "aiosqlite": "aiosqlite>=0.20.0",
        }
        lines = [
            "# Auto-generated by CodeAgentFlow",
            f"# {len(imports)} dependencies extracted from code AST analysis",
            "",
        ]
        for imp in imports:
            pkg = imp.replace("_", "-").lower()
            line = mapping.get(imp, mapping.get(pkg, f"{imp}>=0.1.0"))
            lines.append(line)
        return "\n".join(lines) + "\n"

    @staticmethod
    def _generate_makefile(state) -> str:
        test_files = []
        if state.unit_test_output:
            for t in state.unit_test_output.get("tests", []):
                test_files.append(t.get("path", "test_untitled.py"))
        test_targets = " ".join(f"code/{p}" for p in test_files) if test_files else "tests/"
        entry = ""
        if state.code_dev_output:
            for f in state.code_dev_output.get("files", []):
                content = f.get("content", "")
                if "uvicorn" in content or "app = FastAPI" in content:
                    entry = f"uvicorn {f.get('path', 'main.py').replace('.py', '')}:app --reload"
                    break
        if not entry:
            entry = "python code/main.py"
        return f"""# Auto-generated by CodeAgentFlow
.PHONY: install test run clean

install:
\tpip install -r requirements.txt

test:
\tpytest {test_targets} -v

run:
\t{entry}

clean:
\tfind . -type d -name __pycache__ -exec rm -rf {{}} + 2>/dev/null || true
"""

    @staticmethod
    def _generate_dockerfile(state, imports: list[str]) -> str:
        has_uvicorn = "fastapi" in imports or "uvicorn" in str(imports)
        if has_uvicorn:
            cmd = 'CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]'
        else:
            cmd = 'CMD ["python", "main.py"]'
        return f"""# Auto-generated by CodeAgentFlow
FROM python:3.12-slim

WORKDIR /app
COPY code/ /app/code/
COPY requirements.txt /app/

RUN pip install --no-cache-dir -r requirements.txt

EXPOSE 8000
{cmd}
"""

    @staticmethod
    def _generate_changelog(state) -> str:
        lines = ["# CHANGELOG", ""]
        for r in state.correction_history:
            rec = r if isinstance(r, CorrectionRecord) else CorrectionRecord(**r)
            lines.append(f"## v{rec.round_index + 1} — {rec.timestamp}")
            lines.append(f"- **修正内容**: {rec.input_text}")
            if rec.diff_summary:
                lines.append(f"- **效果**: {rec.diff_summary}")
            lines.append("")
        return "\n".join(lines)

    # ── Document splitting ──

    @staticmethod
    def _split_doc_sections(doc_output: dict) -> tuple[str, str, str]:
        """Split LLM output into README, API, and ADVANCED content."""
        sections = doc_output.get("sections", [])
        readme = ""
        api_doc = ""
        advanced = ""
        for s in sections:
            title = s.get("title", s.get("heading", ""))
            content = s.get("content", s.get("body", ""))
            if not content:
                continue
            if "README" in title.upper() or "readme" in title.lower():
                readme = content
            elif "API" in title.upper() or "api" in title.lower() or "接口" in title:
                api_doc = content
            elif "ADVANCED" in title.upper() or "advanced" in title.lower() or "高级" in title or "架构" in title:
                advanced = content
        # Fallback: if LLM didn't follow the section naming exactly, use position
        if not readme and not api_doc and not advanced:
            if len(sections) >= 1:
                readme = sections[0].get("content", sections[0].get("body", ""))
            if len(sections) >= 2:
                api_doc = sections[1].get("content", sections[1].get("body", ""))
            if len(sections) >= 3:
                advanced = sections[2].get("content", sections[2].get("body", ""))
        return readme, api_doc, advanced

    # ── Quality gate ──

    @staticmethod
    def _quality_gate(doc_output: dict, imports_list: list[str], ast_routes: list[dict], state) -> str:
        """Score delivery quality across dimensions and return a markdown report."""
        readme, api, advanced = AgentOrchestrator._split_doc_sections(doc_output)
        scores = {}

        # Dimension 1: Documentation completeness
        doc_score = 100
        if not readme:
            doc_score -= 30
        if not api:
            doc_score -= 25
        if not advanced:
            doc_score -= 15
        if len(readme) < 200:
            doc_score -= 10
        if len(api) < 100:
            doc_score -= 10
        if len(advanced) < 100:
            doc_score -= 10
        scores["文档完整性"] = max(0, doc_score)

        # Dimension 2: API endpoint coverage (hard facts check)
        api_score = 100
        if ast_routes:
            covered = sum(1 for r in ast_routes if r['path'] in api)
            api_score = max(0, int(covered / len(ast_routes) * 100)) if ast_routes else 100
        scores["API覆盖度"] = api_score

        # Dimension 3: Dependency accuracy
        dep_score = 100
        if imports_list and not doc_output.get("dependencies"):
            dep_score = 70
        scores["依赖精度"] = dep_score

        # Dimension 4: Code artifacts
        code_score = 100
        if not state.code_dev_output:
            code_score -= 30
        if not state.unit_test_output:
            code_score -= 20
        if not state.static_scan_output:
            code_score -= 10
        scores["产出物完整度"] = max(0, code_score)

        # Dimension 5: Security posture
        sec_score = 100
        scan = state.static_scan_output or {}
        high_count = scan.get("high_severity_count", 0)
        issues = scan.get("issues", [])
        if high_count > 0:
            sec_score = max(0, 100 - high_count * 15)
        elif issues:
            sec_score = max(0, 100 - len(issues) * 5)
        scores["安全态势"] = sec_score

        overall = sum(scores.values()) // len(scores)

        lines = [
            "# 交付物质量评分",
            "",
            f"**综合评分**: {overall}/100",
            f"**评级**: {'🏆 优秀' if overall >= 85 else '👍 良好' if overall >= 70 else '⚠️ 一般' if overall >= 50 else '🔴 需改进'}",
            "",
            "| 维度 | 评分 | 说明 |",
            "|------|------|------|",
        ]
        scan = state.static_scan_output or {}
        high_count = scan.get("high_severity_count", 0)
        issues = scan.get("issues", [])
        dim_notes = {
            "文档完整性": f"{'✅' if doc_score >= 70 else '⚠️'} README {'已' if readme else '未'}生成, API {'已' if api else '未'}生成",
            "API覆盖度": f"{'✅' if api_score >= 70 else '⚠️'} AST 提取 {len(ast_routes)} 个端点, 文档覆盖 {api_score}%",
            "依赖精度": f"{'✅' if dep_score >= 70 else '⚠️'} 提取 {len(imports_list)} 个第三方库",
            "产出物完整度": f"{'✅' if code_score >= 70 else '⚠️'} 代码/测试/扫描/文档",
            "安全态势": f"{'✅' if sec_score >= 70 else '⚠️'} 高危: {high_count}, 总问题: {len(issues)}",
        }
        for dim, score in scores.items():
            note = dim_notes.get(dim, "")
            lines.append(f"| {dim} | {score}/100 | {note} |")

        return "\n".join(lines)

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
        async for chunk in graph.astream(initial, config, stream_mode="updates"):
            for node_name, state_update in chunk.items():
                if node_name == "__interrupt__":
                    continue
                if state_update is None:
                    continue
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
        return self.get_state(task_id)

    async def resume(self, task_id: str, correction_input: str = "", confirmed: bool = False, fix_scope: str = "full") -> GlobalState:
        graph = self.build()
        current = self.get_state(task_id)
        if current is None:
            raise RuntimeError(f"No checkpoint found for task {task_id}")
        config = {"configurable": {"thread_id": task_id}}
        # Pre-parse the instruction so fix_scope routing works correctly
        instr = self._parse_correction_instruction(correction_input)
        if fix_scope and fix_scope != "full":
            instr.fix_scope = FixScope(fix_scope)
        graph.update_state(config, {
            "correction_input": correction_input,
            "correction_confirmed": confirmed,
            "correction_active": False,
            "correction_instruction": instr.model_dump(),
            "fix_scope": instr.fix_scope.value,
        })
        async for chunk in graph.astream(None, config, stream_mode="updates"):
            for node_name, state_update in chunk.items():
                if node_name == "__interrupt__":
                    continue
                if state_update is None:
                    continue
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
        return self.get_state(task_id)

    def get_state(self, task_id: str) -> GlobalState | None:
        graph = self.build()
        config = {"configurable": {"thread_id": task_id}}
        state = graph.get_state(config)
        if state and state.values:
            return GlobalState(**state.values)
        return None

    def reset(self):
        self.arbitration.clear_history()
        self.trust_scores = {
            role: TrustScore(role) for role in self.trust_scores
        }
        # Never reset _graph or _checkpointer — doing so loses all previous
        # task states. Each pipeline run uses a unique thread_id (task_id)
        # so checkpoints are isolated without needing a fresh MemorySaver.
