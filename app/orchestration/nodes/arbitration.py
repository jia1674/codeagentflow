"""Arbitration node — runs rule engine + LLM semantic check, decides pass/fix/hitl."""

from __future__ import annotations

import time

from app.agents.arbitration import Conflict, ConflictReport, ConflictType, RouteAction
from app.orchestration.nodes.base import NodeContext, error_result
from app.orchestration.state import GlobalState
from app.runners.formatters import (
    collect_outputs,
    fmt_acceptance,
    fmt_review,
    fmt_scan,
    fmt_test_results,
)

NODE_NAME = "arbitration"

# Maximum number of automatic correction rounds before forcing HITL.
# Different conflict types can alternate and evade the per-type deadlock
# detector (which only fires on ≥2 consecutive same-type conflicts).
# This global cap catches those cycles.
_MAX_AUTO_FIX_ROUNDS = 5


async def node_arbitration(nctx: NodeContext, state: GlobalState) -> dict:
    if state.error:
        return {"current_stage": "error", "completed": True}
    t0 = time.time()
    try:
        agent = nctx.agents["arbitration_agent"]
        agent_outputs = collect_outputs(state)

        if not agent_outputs:
            return {
                "arbitration_report": ConflictReport(task_id=state.task_id).to_dict(),
                "correction_active": True,
            }

        # Inject correction/hitl input into requirement if present
        requirement = state.requirement
        note = (
            nctx.format_correction_note(state, "arbitration_agent")
            if nctx.format_correction_note else ""
        )
        if note:
            requirement = f"{requirement}\n\n{note}"

        # Correction verification: compare against pre-correction snapshot
        correction_verification = ""
        correction_stalled = False
        if state.correction_snapshot and nctx.take_snapshot and nctx.compute_diff_summary:
            current_snapshot = nctx.take_snapshot(state)
            diff = nctx.compute_diff_summary(state.correction_snapshot, current_snapshot)
            correction_verification = f"\n\n[修正效果验证] {diff}"
            if "未变化" in diff and state.fix_count > 0:
                correction_verification += "\n⚠️ 代码未发生变更，修正可能未生效"
            correction_stalled = "代码文件未变化" in diff and state.fix_count >= 2

        report = await agent.arbitrate(
            task_id=state.task_id,
            agent_outputs=agent_outputs,
            trust_scores=nctx.trust_scores,
            original_requirement=(
                requirement + correction_verification + fmt_test_results(state)
            ),
            acceptance_context=fmt_acceptance(state),
            scan_context=fmt_scan(state),
            review_context=fmt_review(state),
            test_results=state.test_results,
        )

        if correction_stalled and nctx.force_hitl_for_stalled:
            nctx.force_hitl_for_stalled(report)

        # Global guard: escalate to HITL when total correction rounds
        # exceed the cap, even if individual conflict types haven't
        # triggered the per-type deadlock detector yet.  This catches
        # alternating conflict patterns that the per-type detector misses.
        if state.fix_count >= _MAX_AUTO_FIX_ROUNDS and report.next_action != RouteAction.HITL.value:
            logger.warning(
                "Task %s: fix_count=%d exceeds max %d, forcing HITL (was: %s/%s)",
                state.task_id, state.fix_count, _MAX_AUTO_FIX_ROUNDS,
                report.level, report.next_action,
            )
            report.conflicts.append(Conflict(
                type=ConflictType.DEADLOCK.value,
                severity=0.9,
                involved_roles=["arbitration_agent"],
                detail=(
                    f"修正轮次已达 {state.fix_count} 次（上限 {_MAX_AUTO_FIX_ROUNDS}），"
                    "自动修正未能收敛，需要人工介入明确修复策略"
                ),
                evidence={
                    "total_fix_count": state.fix_count,
                    "max_allowed": _MAX_AUTO_FIX_ROUNDS,
                },
            ))
            report.total_severity = max(report.total_severity, 0.9)
            report.level = "heavy"
            report.next_action = RouteAction.HITL.value

        agent.record_arbitration_result(nctx.trust_scores, report)

        next_fix_count = state.fix_count
        if report.is_fix_once:
            next_fix_count += 1

        return {
            "arbitration_report": report.to_dict(),
            "fix_count": next_fix_count,
            "correction_active": True,
            "completed": False,   # mutual exclusion with correction_active
            "current_stage": "arbitration_done",
            "node_timings": {**state.node_timings, NODE_NAME: round(time.time() - t0, 3)},
        }
    except Exception as exc:
        return error_result(exc, NODE_NAME)
