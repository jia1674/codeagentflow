"""StaticScan node — runs ruff + bandit tools, then LLM semantic scan."""

from __future__ import annotations

import asyncio
import logging
import tempfile
import time

from app.orchestration.nodes.base import (
    NodeContext,
    check_empty_output,
    execute_agent_with_retry,
    error_result,
)
from app.orchestration.state import GlobalState
from app.runners.formatters import fmt_acceptance, fmt_code, fmt_tool_results
from app.runners.sandbox import run_bandit, run_ruff, write_code_to_temp_dir

logger = logging.getLogger(__name__)
NODE_NAME = "static_scan"


async def node_static_scan(nctx: NodeContext, state: GlobalState) -> dict:
    if state.error:
        return {"current_stage": NODE_NAME, "error": str(state.error)}
    t0 = time.time()
    try:
        # Run external tools (ruff + bandit) on generated code
        tool_output = None
        if state.mock_mode == "off":
            try:
                with tempfile.TemporaryDirectory(prefix="static_scan_") as work_dir:
                    write_code_to_temp_dir(state, work_dir)
                    tool_output = {
                        "ruff": await asyncio.to_thread(run_ruff, work_dir),
                        "bandit": await asyncio.to_thread(run_bandit, work_dir),
                    }
            except Exception as exc:
                logger.warning(
                    f"static_scan: tool execution failed: {exc}, falling back to LLM-only"
                )

        agent = nctx.agents["static_scan_agent"]
        is_retry = state.fix_count > 0
        code_text = fmt_code(state, delta_only=is_retry)
        acceptance_text = fmt_acceptance(state)
        tool_results = fmt_tool_results(tool_output)
        correction_note = (
            nctx.format_correction_note(state, "static_scan_agent")
            if nctx.format_correction_note else ""
        )
        prompt = (
            f"## 原始需求\n{state.requirement}\n\n"
            f"## 验收标准\n{acceptance_text}\n\n"
            f"## 工具检测结果\n{tool_results}\n\n"
            f"## 代码\n{code_text}"
        )
        if correction_note:
            prompt += f"\n\n{correction_note}"
        output = await execute_agent_with_retry(
            agent, state.task_id, state.requirement, prompt, NODE_NAME,
        )
        if err := check_empty_output(output.raw_json, "static_scan_agent"):
            return err
        return {
            "static_scan_output": output.raw_json,
            "agent_confidences": {**state.agent_confidences, "static_scan_agent": output.confidence},
            "node_timings": {**state.node_timings, NODE_NAME: round(time.time() - t0, 3)},
        }
    except Exception as exc:
        return error_result(exc, NODE_NAME)
