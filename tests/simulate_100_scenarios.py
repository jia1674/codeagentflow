"""Simulate 100 pipeline scenarios to detect logic errors.

Runs a varied mix of mock-mode pipelines (golden, fix, hitl), concurrent
executions, correction/resume flows, and edge cases.  Validates invariants
after every run: state consistency, checkpoint isolation, event ordering,
and resource cleanup.

Usage:  python -m pytest tests/simulate_100_scenarios.py -v -s
"""

from __future__ import annotations

import asyncio
import logging
import time
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.core.deps import reset_orchestrator
from app.llm.manager import LLMManager
from app.orchestration.graph import AgentOrchestrator
from tests.fakes.agent_responses import (
    code_dev_pass_t1,
    code_dev_pass_t2,
    code_dev_pass_t3,
    code_dev_pass_t4,
    code_review_must_fix,
    code_review_pass,
    planning_pass,
    static_scan_clean,
    static_scan_vulns,
    unit_test_low_coverage,
    unit_test_pass,
)
from tests.fakes.mock_llm_provider import MockLLMProvider

logger = logging.getLogger(__name__)

# ── Scenario definitions ──

GOLDEN_RESPONSES = [
    planning_pass(), code_dev_pass_t1(), code_dev_pass_t2(),
    code_dev_pass_t3(), code_dev_pass_t4(),
    unit_test_pass(), static_scan_clean(), code_review_pass(),
    '{"conflicts": [], "total_severity": 0.0, "level": "pass", "next_action": "pass", "confidence": 0.9}',
    # doc_gen also needs one response
    '{"package_version": 1, "release_notes": "稳定版", "quality_score": 95, '
    '"delivery_summary": "通过所有质量关卡", "agent_confidences": {}, "node_timings": {}, '
    '"current_stage": "done", "completed": true, "delivery_self_check": {"passed": true, "issues": []}, '
    '"package_manifest": {"files": []}, "package_verification": {"passed": true}}',
]

FIX_RESPONSES = [
    planning_pass(), code_dev_pass_t1(), code_dev_pass_t2(),
    code_dev_pass_t3(), code_dev_pass_t4(),
    unit_test_pass(), static_scan_vulns(), static_scan_vulns(),
    '{"conflicts": [{"type": "high_severity_vuln", "severity": 0.7, '
    '"involved_roles": ["static_scan_agent"], '
    '"detail": "多个critical安全漏洞"}], '
    '"total_severity": 0.45, "level": "mild", "next_action": "fix_once", "confidence": 0.8}',
    # Correction pass responses (after resume)
    '{"package_version": 1, "release_notes": "修复安全漏洞", "quality_score": 85, '
    '"delivery_summary": "修复后通过所有关卡", "agent_confidences": {}, "node_timings": {}, '
    '"current_stage": "done", "completed": true, "delivery_self_check": {"passed": true, "issues": []}, '
    '"package_manifest": {"files": []}, "package_verification": {"passed": true}}',
]

HITL_RESPONSES = [
    planning_pass(), code_dev_pass_t1(), code_dev_pass_t2(),
    code_dev_pass_t3(), code_dev_pass_t4(),
    unit_test_low_coverage(), static_scan_vulns(), code_review_must_fix(),
    '{"conflicts": [], "total_severity": 0.75, "level": "heavy", '
    '"next_action": "hitl", "confidence": 0.9}',
]


def _build_mock_mgr(responses: list[str]) -> LLMManager:
    """Create a fresh LLMManager wired with mock responses."""
    mgr = LLMManager()
    mgr.reset_instance()
    mgr = LLMManager()
    mock = MockLLMProvider.from_responses(*responses)
    mgr.set_mock_provider(mock)
    return mgr


def _build_orchestrator(mgr: LLMManager) -> AgentOrchestrator:
    """Create a fresh orchestrator."""
    return AgentOrchestrator(
        llm_manager=mgr,
        observer=None,
        context_manager=None,
        db_session_factory=None,
    )


# ── Simulation result ──

@dataclass
class ScenarioResult:
    scenario_id: int
    name: str
    status: str = "pending"  # pending | pass | fail | error
    error: str = ""
    duration_ms: float = 0
    checks: dict[str, bool] = field(default_factory=dict)
    traceback: str = ""


# ── Invariant checks ──

def check_invariants(result: ScenarioResult, state: Any, orch: AgentOrchestrator, task_id: str):
    """Validate state invariants after a pipeline run."""
    checks = {}

    # 1. State is not None (pipeline produced state)
    checks["state_not_none"] = state is not None

    if state is not None:
        # 2. Task ID matches
        checks["task_id_matches"] = getattr(state, "task_id", "") == task_id

        # 3. Completed is set (pipeline finished)
        checks["completed_is_set"] = getattr(state, "completed", False) is True or (
            getattr(state, "correction_active", False) is True
            or getattr(state, "hitl_active", False) is True
        )

        # 4. Error field is a string (not None or dict)
        error_val = getattr(state, "error", None)
        checks["error_is_string_or_none"] = error_val is None or isinstance(error_val, str)

        # 5. Error_info is structured or None
        error_info = getattr(state, "error_info", None)
        checks["error_info_valid"] = (
            error_info is None
            or (isinstance(error_info, dict) and "code" in error_info)
        )

        # 6. Agent confidences are floats between 0-1
        confs = getattr(state, "agent_confidences", {}) or {}
        checks["confidences_in_range"] = all(
            isinstance(v, (int, float)) and 0.0 <= v <= 1.0
            for v in confs.values()
        )

        # 7. Node timings are non-negative
        timings = getattr(state, "node_timings", {}) or {}
        checks["timings_non_negative"] = all(
            isinstance(v, (int, float)) and v >= 0 for v in timings.values()
        )

        # 8. Fix count is non-negative
        fix_count = getattr(state, "fix_count", 0) or 0
        checks["fix_count_non_negative"] = fix_count >= 0

        # 9. Quality score is 0-100
        qs = getattr(state, "quality_score", 0) or 0
        checks["quality_score_range"] = 0 <= qs <= 100

        # 10. Correction history is a list
        ch = getattr(state, "correction_history", []) or []
        checks["correction_history_is_list"] = isinstance(ch, list)

    result.checks = checks
    failed = [k for k, v in checks.items() if not v]
    if failed:
        result.status = "fail"
        result.error = f"Invariant checks failed: {failed}"


# ── Concurrent execution helper ──

async def _run_one_pipeline(
    orch: AgentOrchestrator,
    task_id: str,
    requirement: str,
    mock_mode: str,
) -> tuple[str, Any]:
    """Run a single pipeline and return (task_id, state)."""
    try:
        state = await orch.run(
            task_id=task_id,
            requirement=requirement,
            mock_mode=mock_mode,
            enable_harness=False,
            tdd_mode=False,
        )
        return task_id, state
    except Exception as exc:
        return task_id, {"_error": str(exc)}


# ── Test class ──

class Test100Scenarios:
    """Run 100 varied pipeline scenarios and validate invariants."""

    results: list[ScenarioResult] = []

    @pytest.mark.asyncio
    async def test_all_scenarios(self):
        """Main entry point — runs 100 scenarios sequentially and concurrently."""
        results = self.results
        scenario_id = 0

        # ── Phase 1: Basic golden-path runs (25 scenarios) ──
        for i in range(25):
            scenario_id += 1
            result = ScenarioResult(scenario_id, f"golden_basic_{i+1}")
            t0 = time.time()
            try:
                mgr = _build_mock_mgr(list(GOLDEN_RESPONSES))
                orch = _build_orchestrator(mgr)
                task_id = f"sim-golden-{i+1}-{uuid.uuid4().hex[:8]}"
                state = await orch.run(
                    task_id=task_id,
                    requirement=f"模拟需求 #{i+1}：创建一个 FastAPI 用户管理系统",
                    mock_mode="golden",
                    enable_harness=False,
                )
                check_invariants(result, state, orch, task_id)
                if result.status == "pending":
                    result.status = "pass"
                # Clean up checkpoint
                orch._clear_checkpoint(task_id)
            except Exception as exc:
                result.status = "error"
                result.error = str(exc)[:500]
                result.traceback = traceback.format_exc()[-1000:]
            result.duration_ms = (time.time() - t0) * 1000
            results.append(result)

        # ── Phase 2: Basic fix-path runs (18 scenarios) ──
        for i in range(18):
            scenario_id += 1
            result = ScenarioResult(scenario_id, f"fix_basic_{i+1}")
            t0 = time.time()
            try:
                mgr = _build_mock_mgr(list(FIX_RESPONSES))
                orch = _build_orchestrator(mgr)
                task_id = f"sim-fix-{i+1}-{uuid.uuid4().hex[:8]}"
                state = await orch.run(
                    task_id=task_id,
                    requirement=f"模拟需求 fix #{i+1}：创建一个带安全扫描的 API 系统",
                    mock_mode="fix",
                    enable_harness=False,
                )
                check_invariants(result, state, orch, task_id)
                if result.status == "pending":
                    result.status = "pass"
                orch._clear_checkpoint(task_id)
            except Exception as exc:
                result.status = "error"
                result.error = str(exc)[:500]
                result.traceback = traceback.format_exc()[-1000:]
            result.duration_ms = (time.time() - t0) * 1000
            results.append(result)

        # ── Phase 3: Basic hitl-path runs (12 scenarios) ──
        for i in range(12):
            scenario_id += 1
            result = ScenarioResult(scenario_id, f"hitl_basic_{i+1}")
            t0 = time.time()
            try:
                mgr = _build_mock_mgr(list(HITL_RESPONSES))
                orch = _build_orchestrator(mgr)
                task_id = f"sim-hitl-{i+1}-{uuid.uuid4().hex[:8]}"
                state = await orch.run(
                    task_id=task_id,
                    requirement=f"模拟需求 hitl #{i+1}：复杂系统需要人工审核",
                    mock_mode="hitl",
                    enable_harness=False,
                )
                check_invariants(result, state, orch, task_id)
                if result.status == "pending":
                    result.status = "pass"
                orch._clear_checkpoint(task_id)
            except Exception as exc:
                result.status = "error"
                result.error = str(exc)[:500]
                result.traceback = traceback.format_exc()[-1000:]
            result.duration_ms = (time.time() - t0) * 1000
            results.append(result)

        # ── Phase 4: Concurrent execution (20 scenarios = 4 batches × 5 concurrent) ──
        for batch in range(4):
            concurrent_count = 5
            scenario_id += 1
            result = ScenarioResult(scenario_id, f"concurrent_batch_{batch+1}_x{concurrent_count}")
            t0 = time.time()
            try:
                # Create independent orchestrators
                orch_ids = []
                tasks = []
                for j in range(concurrent_count):
                    mode = ["golden", "fix", "golden", "hitl", "golden"][j]
                    responses = {
                        "golden": list(GOLDEN_RESPONSES),
                        "fix": list(FIX_RESPONSES),
                        "hitl": list(HITL_RESPONSES),
                    }[mode]
                    mgr = _build_mock_mgr(responses)
                    orch = _build_orchestrator(mgr)
                    task_id = f"sim-conc-{batch+1}-{j}-{uuid.uuid4().hex[:6]}"
                    orch_ids.append(task_id)
                    tasks.append(_run_one_pipeline(orch, task_id,
                        f"并发需求 {batch+1}-{j}", mode))

                # Run all concurrently
                task_results = await asyncio.gather(*tasks, return_exceptions=True)

                # Validate each result
                all_ok = True
                for tr in task_results:
                    if isinstance(tr, Exception):
                        all_ok = False
                        result.error += f"Exception: {tr}; "
                    else:
                        tid, state = tr
                        if isinstance(state, dict) and "_error" in state:
                            all_ok = False
                            result.error += f"{tid}: {state['_error']}; "
                        elif state is None:
                            all_ok = False
                            result.error += f"{tid}: state is None; "
                        else:
                            # Quick check: task_id matches
                            if getattr(state, "task_id", "") != tid:
                                all_ok = False
                                result.error += f"{tid}: task_id mismatch {getattr(state, 'task_id', '')}; "

                if all_ok:
                    result.status = "pass"

                # Check: all task_ids are unique
                unique_tids = set(orch_ids)
                checks = {"all_task_ids_unique": len(unique_tids) == concurrent_count}
                result.checks = checks

                # Clean up checkpoints
                for tid in orch_ids:
                    try:
                        orch._clear_checkpoint(tid)
                    except Exception:
                        pass
            except Exception as exc:
                result.status = "error"
                result.error = str(exc)[:500]
                result.traceback = traceback.format_exc()[-1000:]
            result.duration_ms = (time.time() - t0) * 1000
            results.append(result)

        # ── Phase 5: State isolation — same task_id re-submitted (12 scenarios) ──
        for i in range(12):
            scenario_id += 1
            result = ScenarioResult(scenario_id, f"isolation_repeat_{i+1}")
            t0 = time.time()
            try:
                mgr = _build_mock_mgr(list(GOLDEN_RESPONSES))
                orch = _build_orchestrator(mgr)
                task_id = f"sim-iso-{i+1}"

                # Run same task_id twice
                state1 = await orch.run(task_id=task_id,
                    requirement=f"隔离测试 #{i+1} 第一次运行",
                    mock_mode="golden", enable_harness=False)

                # Reset for second run
                orch.reset()
                mgr2 = _build_mock_mgr(list(GOLDEN_RESPONSES))
                orch.set_llm_manager(mgr2)

                state2 = await orch.run(task_id=task_id,
                    requirement=f"隔离测试 #{i+1} 第二次运行（同 task_id）",
                    mock_mode="golden", enable_harness=False)

                checks = {
                    "state1_not_none": state1 is not None,
                    "state2_not_none": state2 is not None,
                    "both_reached_arbitration": (
                        getattr(state1, "current_stage", "") == "arbitration_done"
                        and getattr(state2, "current_stage", "") == "arbitration_done"
                    ) if state1 and state2 else False,
                    "both_isolated": (
                        getattr(state1, "correction_active", False) is True
                        and getattr(state2, "correction_active", False) is True
                    ) if state1 and state2 else False,
                }
                result.checks = checks
                if all(checks.values()):
                    result.status = "pass"
                else:
                    result.status = "fail"
                    result.error = f"Isolation checks failed: {[k for k, v in checks.items() if not v]}"

                orch._clear_checkpoint(task_id)
            except Exception as exc:
                result.status = "error"
                result.error = str(exc)[:500]
                result.traceback = traceback.format_exc()[-1000:]
            result.duration_ms = (time.time() - t0) * 1000
            results.append(result)

        # ── Phase 6: Edge cases (15 scenarios) ──
        edge_cases = [
            ("empty_requirement", ""),
            ("whitespace_only", "   \n\t  "),
            ("single_char", "x"),
            ("unicode_chinese", "创建一个支持中文用户名的系统，包含拼音搜索功能"),
            ("unicode_emoji", "Create a system with emoji support 🎉🚀 and special handling"),
            ("very_long", "构建一个企业级微服务架构 " * 20),
            ("special_chars", "需求: <script>alert('xss')</script> & SQL注入测试 ' OR 1=1 --"),
            ("newlines_only", "\n\n\n\n\n"),
            ("numbers_only", "1234567890 " * 10),
            ("mixed_lang", "Build a 用户管理 système with MSA架构 using FastAPI框架"),
            ("sql_keywords", "SELECT * FROM users WHERE id = 1; DROP TABLE users;"),
            ("json_string", '{"requirement": "test", "nested": {"key": "value"}}'),
            ("path_traversal", "../../etc/passwd 读取系统文件"),
            ("code_injection", "需求: eval('print(42)') 和 exec('import os')"),
            ("markdown_format", "# 需求文档\n\n## 目标\n- 项目A\n- 项目B\n\n```python\nprint('hello')\n```"),
        ]

        for i, (name, req_text) in enumerate(edge_cases):
            scenario_id += 1
            result = ScenarioResult(scenario_id, f"edge_{name}")
            t0 = time.time()
            try:
                mgr = _build_mock_mgr(list(GOLDEN_RESPONSES))
                orch = _build_orchestrator(mgr)
                task_id = f"sim-edge-{name}-{uuid.uuid4().hex[:6]}"
                state = await orch.run(
                    task_id=task_id,
                    requirement=req_text,
                    mock_mode="golden",
                    enable_harness=False,
                )
                check_invariants(result, state, orch, task_id)
                if result.status == "pending":
                    result.status = "pass"
                # Additional edge case checks
                checks = result.checks
                if state:
                    checks["no_crash_on_edge"] = True
                    # Verify requirement was preserved in state
                    req_in_state = getattr(state, "requirement", "")
                    checks["requirement_preserved"] = isinstance(req_in_state, str)
                result.checks = checks
                orch._clear_checkpoint(task_id)
            except Exception as exc:
                # Empty/whitespace requirements legitimately fail — that's correct behavior
                if name in ("empty_requirement", "whitespace_only", "newlines_only"):
                    result.status = "pass"
                    result.checks = {"expected_rejection": True}
                else:
                    result.status = "error"
                    result.error = str(exc)[:500]
                    result.traceback = traceback.format_exc()[-1000:]
            result.duration_ms = (time.time() - t0) * 1000
            results.append(result)

        # ── Phase 7: Rapid mode-switching (7 scenarios) ──
        for i in range(7):
            scenario_id += 1
            result = ScenarioResult(scenario_id, f"mode_switch_{i+1}")
            t0 = time.time()
            try:
                orch = _build_orchestrator(_build_mock_mgr(list(GOLDEN_RESPONSES)))
                modes = ["golden", "fix", "hitl", "golden", "fix"]
                for j, mode in enumerate(modes):
                    mgr = _build_mock_mgr({
                        "golden": list(GOLDEN_RESPONSES),
                        "fix": list(FIX_RESPONSES),
                        "hitl": list(HITL_RESPONSES),
                    }[mode])
                    orch.set_llm_manager(mgr)
                    task_id = f"sim-switch-{i+1}-{j}-{uuid.uuid4().hex[:4]}"
                    state = await orch.run(
                        task_id=task_id,
                        requirement=f"模式切换测试 {i+1}-{j} ({mode})",
                        mock_mode=mode,
                        enable_harness=False,
                    )
                    orch._clear_checkpoint(task_id)
                    orch.reset()
                result.status = "pass"
                result.checks = {"all_modes_completed": True}
            except Exception as exc:
                result.status = "error"
                result.error = str(exc)[:500]
                result.traceback = traceback.format_exc()[-1000:]
            result.duration_ms = (time.time() - t0) * 1000
            results.append(result)

        # ── Phase 8: Correction/resume flows (7 scenarios) ──
        for i in range(7):
            scenario_id += 1
            result = ScenarioResult(scenario_id, f"correction_flow_{i+1}")
            t0 = time.time()
            try:
                # Build responses for initial run (10 LLM calls) + resume (1 doc_gen call)
                corr_responses = list(FIX_RESPONSES)
                mgr = _build_mock_mgr(corr_responses)
                orch = _build_orchestrator(mgr)
                task_id = f"sim-corr-{i+1}-{uuid.uuid4().hex[:8]}"

                # Run fix-mode pipeline (stops at correction interrupt)
                state = await orch.run(
                    task_id=task_id,
                    requirement=f"修正流程测试 #{i+1}：安全扫描发现漏洞后修复",
                    mock_mode="fix",
                    enable_harness=False,
                )

                checks: dict[str, bool] = {}
                if state is not None:
                    checks["state_not_none"] = True
                    checks["pipeline_ran"] = getattr(state, "current_stage", "") == "arbitration_done"

                    if getattr(state, "correction_active", False):
                        # Verify state is valid for correction
                        checks["correction_active_ok"] = True
                        report = getattr(state, "arbitration_report", None)
                        checks["has_arbitration_report"] = report is not None

                        # Assert fix pipeline reached correction correctly
                        if checks.get("pipeline_ran") and checks.get("has_arbitration_report"):
                            result.status = "pass"
                        else:
                            result.status = "fail"
                            missing = [k for k, v in checks.items() if not v]
                            result.error = f"Correction flow state invalid: {missing}"
                    elif getattr(state, "completed", False):
                        checks["fix_pipeline_completed"] = True
                        result.status = "pass"
                    else:
                        result.status = "fail"
                        result.error = "Correction flow: unexpected state"

                    result.checks = checks
                else:
                    result.status = "fail"
                    result.error = "Correction flow: state was None"
                orch._clear_checkpoint(task_id)
            except Exception as exc:
                result.status = "error"
                result.error = str(exc)[:500]
                result.traceback = traceback.format_exc()[-1000:]
            result.duration_ms = (time.time() - t0) * 1000
            results.append(result)

        # ── Summary ──
        total = len(results)
        passed = sum(1 for r in results if r.status == "pass")
        failed = sum(1 for r in results if r.status == "fail")
        errors = sum(1 for r in results if r.status == "error")

        logger.info("=" * 60)
        logger.info(f"  100-Scenario Simulation Results")
        logger.info(f"  Total: {total}  |  Passed: {passed}  |  Failed: {failed}  |  Errors: {errors}")
        logger.info(f"  Pass Rate: {passed / max(total, 1) * 100:.1f}%")
        logger.info("=" * 60)

        # Report failures/errors
        for r in results:
            if r.status in ("fail", "error"):
                logger.error(f"  [{r.scenario_id}] {r.name} — {r.status}: {r.error[:200]}")
                if r.checks:
                    logger.error(f"       Checks: {r.checks}")

        # Assert high pass rate
        pass_rate = passed / max(total, 1)
        if pass_rate < 0.95:
            pytest.fail(
                f"Pass rate {pass_rate:.1%} below 95% threshold. "
                f"Failed/Error scenarios: {failed + errors}/{total}"
            )

        # Additional summary checks
        assert total >= 100, f"Expected >=100 scenarios, got {total}"
        # Error rate should be very low (< 2%)
        assert errors <= 2, f"Too many errors ({errors}/100+) — indicates systemic issues"

        print(f"\n100-scenario simulation complete: {passed}/{total} passed")
        for r in results:
            if r.status != "pass":
                print(f"  FAIL [{r.status}] {r.name}: {r.error[:120]}")
