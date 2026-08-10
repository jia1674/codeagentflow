"""Planning node — decomposes requirements into a DAG of sub-tasks."""

from __future__ import annotations

import time

from app.core.event_bus import event_bus
from app.orchestration.nodes.base import (
    NodeContext,
    check_empty_output,
    execute_agent_streaming,
    execute_agent_with_retry,
    error_result,
)
from app.orchestration.state import GlobalState

NODE_NAME = "planning"


async def node_planning(nctx: NodeContext, state: GlobalState) -> dict:
    if state.error and state.completed:
        return {"current_stage": "planning"}
    t0 = time.time()
    try:
        agent = nctx.agents["planning_agent"]
        prompt = await nctx.build_prompt(state, "planning_agent") if nctx.build_prompt else f"任务需求：{state.requirement}"
        rag_ctx = await nctx.inject_rag_context(state.requirement, "planning") if nctx.inject_rag_context else ""
        if rag_ctx:
            prompt = f"{rag_ctx}\n\n---\n\n{prompt}"

        if state.stream_enabled:
            output = await execute_agent_streaming(
                agent, state.task_id, state.requirement, prompt, NODE_NAME,
                event_bus=event_bus,
            )
        else:
            output = await execute_agent_with_retry(
                agent, state.task_id, state.requirement, prompt, NODE_NAME,
            )

        if output.raw_json == {} or output.raw_json is None:
            return check_empty_output(output.raw_json, "planning_agent")
        return {
            "planning_output": output.raw_json,
            "agent_confidences": {**state.agent_confidences, "planning_agent": output.confidence},
            "current_stage": "planning_done",
            "node_timings": {**state.node_timings, NODE_NAME: round(time.time() - t0, 3)},
        }
    except Exception as exc:
        return error_result(exc, NODE_NAME)
