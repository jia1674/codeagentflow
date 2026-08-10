"""UnitTest node — generates and executes pytest tests in sandbox."""

from __future__ import annotations

import asyncio
import logging
import time

from app.orchestration.nodes._ast_gate import apply_ast_gate
from app.orchestration.nodes.base import (
    NodeContext,
    check_empty_output,
    execute_agent_with_retry,
    error_result,
)
from app.orchestration.state import GlobalState
from app.runners.formatters import fmt_acceptance, fmt_code
from app.runners.sandbox import run_pytest_sandbox

logger = logging.getLogger(__name__)
NODE_NAME = "unit_test"


async def node_unit_test(nctx: NodeContext, state: GlobalState) -> dict:
    """Generate and execute unit tests, with TDD phase awareness.

    TDD Phase 1 (tdd_mode=True, code_dev_output is None):
      Generate tests from acceptance criteria only — no code exists yet.

    TDD Phase 2 or Normal mode (code exists):
      Generate/update tests from code + acceptance, then run pytest sandbox.
      In TDD Phase 2, tests already exist from Phase 1 — skip regeneration,
      only re-run the sandbox against the newly generated code.
    """
    if state.error:
        return {"current_stage": "unit_test"}

    t0 = time.time()

    # ── TDD Phase 1: generate tests from acceptance criteria only ──
    if state.tdd_mode and state.code_dev_output is None:
        return await _tdd_generate_tests(nctx, state, t0)

    # ── TDD Phase 2 or Normal mode ──
    return await _run_and_validate_tests(nctx, state, t0)


async def _tdd_generate_tests(nctx: NodeContext, state: GlobalState, t0: float) -> dict:
    """Generate pytest tests from acceptance criteria (no code context)."""
    try:
        agent = nctx.agents["unit_test_agent"]
        acceptance_text = fmt_acceptance(state)

        if not acceptance_text or acceptance_text == "（无验收标准）":
            return error_result(
                RuntimeError("TDD mode requires acceptance criteria from planning"),
                NODE_NAME,
            )

        prompt = (
            f"## 原始需求\n{state.requirement}\n\n"
            f"## 验收标准\n{acceptance_text}\n\n"
            f"## 指令\n"
            f"基于以上验收标准，生成完整的 pytest 单元测试用例。\n"
            f"为每个验收条件编写至少一个测试函数。\n"
            f"覆盖正常路径、边界条件和异常情况。\n"
            f"测试代码应该能够独立运行（使用 unittest.mock 或 pytest fixtures）。\n"
            f"输出格式：{{\"tests\": [{{\"path\": \"...\", \"content\": \"...\"}}]}}"
        )
        output = await execute_agent_with_retry(
            agent, state.task_id, state.requirement, prompt, NODE_NAME,
        )
        if err := check_empty_output(output.raw_json, "unit_test_agent"):
            return err

        # AST syntax gate (shared utility)
        tests = output.raw_json.get("tests", [])
        await apply_ast_gate(tests, nctx, state.task_id, "unit_test_agent", "test")

        # No sandbox execution — code doesn't exist yet
        return {
            "unit_test_output": output.raw_json,
            "agent_confidences": {**state.agent_confidences, "unit_test_agent": output.confidence},
            "current_stage": "unit_test_tdd_generated",
            "node_timings": {**state.node_timings, NODE_NAME: round(time.time() - t0, 3)},
        }
    except Exception as exc:
        return error_result(exc, NODE_NAME)


async def _run_and_validate_tests(nctx: NodeContext, state: GlobalState, t0: float) -> dict:
    """Generate/update tests then run pytest sandbox.

    TDD Phase 2: tests already generated in Phase 1 — skip LLM, just run sandbox.
    Normal mode: generate tests from code + acceptance, then run sandbox.
    """
    try:
        agent = nctx.agents["unit_test_agent"]
        correction_note = (
            nctx.format_correction_note(state, "unit_test_agent")
            if nctx.format_correction_note else ""
        )

        tdd_phase2 = state.tdd_mode and state.unit_test_output
        result_updates: dict = {}

        # ── TDD Phase 2: tests already exist, skip regeneration ──
        if tdd_phase2:
            tests = state.unit_test_output.get("tests", [])
            # AST syntax check only (tests already generated; no LLM repair needed)
            await apply_ast_gate(tests, nctx, state.task_id, "unit_test_agent", "test", repair=False)
        else:
            # ── Normal mode: generate tests from code + acceptance ──
            code_text = fmt_code(state)
            acceptance_text = fmt_acceptance(state)
            prompt = (
                f"## 原始需求\n{state.requirement}\n\n"
                f"## 验收标准\n{acceptance_text}\n\n"
                f"## 代码\n{code_text}"
            )
            if correction_note:
                prompt += f"\n\n{correction_note}"
            output = await execute_agent_with_retry(
                agent, state.task_id, state.requirement, prompt, NODE_NAME,
            )
            if err := check_empty_output(output.raw_json, "unit_test_agent"):
                return err
            tests = output.raw_json.get("tests", [])

            # AST syntax gate (shared utility)
            await apply_ast_gate(tests, nctx, state.task_id, "unit_test_agent", "test")

            result_updates = {
                "unit_test_output": output.raw_json,
                "agent_confidences": {**state.agent_confidences, "unit_test_agent": output.confidence},
            }

        # Sandbox execution
        if state.mock_mode == "off":
            # ── Harness gate: tool authorization + rate limit before sandbox execution ──
            if state.enable_harness and nctx.rate_limiter:
                try:
                    await nctx.rate_limiter.check("unit_test_agent", "sandbox.execute")
                except Exception as exc:
                    if nctx.interceptor:
                        nctx.interceptor.intercept(exc, agent_role="unit_test_agent", task_id=state.task_id, tool_name="sandbox.execute")
                    return error_result(exc, NODE_NAME)

            code_files = (state.code_dev_output or {}).get("files", [])
            test_results = await asyncio.to_thread(
                run_pytest_sandbox, code_files, tests, enable_harness=state.enable_harness
            )
            if not test_results.get("skipped"):
                logger.info(
                    f"unit_test sandbox: {test_results.get('passed', 0)} passed, "
                    f"{test_results.get('failed', 0)} failed, "
                    f"{test_results.get('errors', 0)} errors"
                )

            # ── Harness: intercept sandbox errors ──
            if state.enable_harness and nctx.interceptor and test_results.get("error"):
                nctx.interceptor.intercept(
                    RuntimeError(test_results["error"]),
                    agent_role="unit_test_agent",
                    task_id=state.task_id,
                    tool_name="sandbox.execute",
                )
        else:
            test_results = {
                "passed": max(1, len(tests) * 3), "failed": 0, "errors": 0,
                "total": max(1, len(tests) * 3), "all_passed": True, "mock": True,
                "summary": "Mock mode — tests assumed passing",
            }

        # ── Persist test results to DB (fire-and-forget, best-effort) ──
        if test_results and not test_results.get("mock"):
            try:
                import asyncio
                loop = asyncio.get_running_loop()
                loop.create_task(_persist_test_results(state, test_results, time.time() - t0))
            except RuntimeError:
                pass  # no running loop (e.g., test/CLI context)

        # ── Observability: log sandbox execution metrics ──
        metrics = test_results.get("metrics", {})
        if metrics:
            try:
                from app.observability.logger import ObservationLogger
                obs = ObservationLogger.get_instance()
                obs.log_sandbox_execution(
                    task_id=state.task_id,
                    tool_name="sandbox.execute",
                    passed=test_results.get("passed", 0),
                    failed=test_results.get("failed", 0),
                    errors=test_results.get("errors", 0),
                    duration_ms=metrics.get("duration_ms", 0),
                    peak_memory_mb=metrics.get("peak_memory_mb", 0),
                    blocked=test_results.get("blocked", False),
                    coverage_line_rate=metrics.get("coverage_line_rate"),
                    coverage_branch_rate=metrics.get("coverage_branch_rate"),
                )
            except Exception:
                pass  # observability is best-effort

        return {
            **result_updates,
            "test_results": test_results,
            "current_stage": "unit_test_done",
            "node_timings": {**state.node_timings, NODE_NAME: round(time.time() - t0, 3)},
        }

    except Exception as exc:
        return error_result(exc, NODE_NAME)


async def _persist_test_results(state, test_results: dict, duration_s: float):
    """Persist test results to HarnessReport table asynchronously."""
    try:
        from app.core.deps import get_db_sessionmaker
        from app.models.harness_report import HarnessReport

        sm = get_db_sessionmaker()
        async with sm() as db:
            report = HarnessReport(
                batch_id=state.batch_id or state.task_id,
                task_id=state.task_id,
                pass_rate=1.0 if test_results.get("all_passed") else (
                    test_results.get("passed", 0) / max(test_results.get("total", 1), 1)
                ),
                sandbox_duration_ms=int(duration_s * 1000),
                agent_confidences=state.agent_confidences,
                error_info=state.error_info,
                line_coverage=(
                    test_results.get("coverage", {}).get("line_rate")
                    if isinstance(test_results.get("coverage"), dict) else None
                ),
                branch_coverage=(
                    test_results.get("coverage", {}).get("branch_rate")
                    if isinstance(test_results.get("coverage"), dict) else None
                ),
                case_results={
                    "test_results": {
                        "passed": test_results.get("passed", 0),
                        "failed": test_results.get("failed", 0),
                        "errors": test_results.get("errors", 0),
                        "total": test_results.get("total", 0),
                    },
                },
            )
            db.add(report)
            await db.commit()
    except Exception:
        pass  # fire-and-forget — don't block the pipeline
