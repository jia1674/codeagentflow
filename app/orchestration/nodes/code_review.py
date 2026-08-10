"""CodeReview node — semantic code review across 5 dimensions."""

from __future__ import annotations

import time

from app.orchestration.nodes.base import (
    NodeContext,
    check_empty_output,
    execute_agent_with_retry,
    error_result,
)
from app.orchestration.state import GlobalState
from app.runners.formatters import (
    fmt_acceptance,
    fmt_code,
    fmt_scan,
    fmt_test_results,
)

NODE_NAME = "code_review"


async def node_code_review(nctx: NodeContext, state: GlobalState) -> dict:
    if state.error:
        return {"current_stage": NODE_NAME, "error": str(state.error)}
    t0 = time.time()
    try:
        agent = nctx.agents["code_review_agent"]
        is_retry = state.fix_count > 0
        code_text = fmt_code(state, delta_only=is_retry)
        scan_text = fmt_scan(state)
        acceptance_text = fmt_acceptance(state)
        correction_note = (
            nctx.format_correction_note(state, "code_review_agent")
            if nctx.format_correction_note else ""
        )
        # Note: static_scan runs in parallel — may not be available on first pass.
        # Check for ``is not None`` rather than truthiness: an empty ``issues: []``
        # list means the scan completed with zero findings, which IS available.
        scan_output = state.static_scan_output
        scan_available = scan_output is not None and isinstance(scan_output.get("issues"), list)
        if scan_available:
            scan_section = f"## 静态扫描结果\n{scan_text}"
        else:
            scan_section = (
                "## 静态扫描结果\n"
                "（静态扫描与本节点并行执行，结果暂不可用；请直接基于代码进行评审）"
            )
        prompt = (
            f"## 原始需求\n{state.requirement}\n\n"
            f"## 验收标准\n{acceptance_text}\n\n"
            f"## 代码\n{code_text}\n\n"
            f"{scan_section}"
            f"{fmt_test_results(state)}"
        )
        if correction_note:
            prompt += f"\n\n{correction_note}"
        output = await execute_agent_with_retry(
            agent, state.task_id, state.requirement, prompt, NODE_NAME,
        )
        if err := check_empty_output(output.raw_json, "code_review_agent"):
            return err
        return {
            "code_review_output": output.raw_json,
            "agent_confidences": {**state.agent_confidences, "code_review_agent": output.confidence},
            "node_timings": {**state.node_timings, NODE_NAME: round(time.time() - t0, 3)},
        }
    except Exception as exc:
        return error_result(exc, NODE_NAME)
