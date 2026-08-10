"""CodeDev node — generates code one sub-task at a time with AST syntax gate."""

from __future__ import annotations

import logging
import time

from app.core.event_bus import event_bus
from app.orchestration.nodes._ast_gate import apply_ast_gate
from app.orchestration.nodes.base import (
    NodeContext,
    check_empty_output,
    execute_agent_streaming,
    execute_agent_with_retry,
    error_result,
)
from app.orchestration.state import GlobalState
from app.runners.formatters import (
    build_task_prompt,
    deps_summary,
    fmt_tests_for_code_dev,
    init_completed_cache,
    update_completed_cache,
)

logger = logging.getLogger(__name__)
NODE_NAME = "code_dev"


async def node_code_dev(nctx: NodeContext, state: GlobalState) -> dict:
    """Sequential task refinement: generate code one sub_task at a time, with AST gate."""
    if state.error:
        return {"current_stage": "code_dev"}
    t0 = time.time()
    if state.code_dev_output:
        state.code_dev_output_prev = state.code_dev_output
    try:
        agent = nctx.agents["code_dev_agent"]
        plan = state.planning_output or {}
        sub_tasks = sorted(plan.get("sub_tasks", []), key=lambda t: t.get("order", 0))

        if not sub_tasks:
            return {"current_stage": "error", "error": "Planning output has no sub_tasks"}

        all_files = []
        completed = init_completed_cache(plan)

        for task in sub_tasks:
            deps_text = deps_summary(completed, task.get("dependencies", []))
            prompt = build_task_prompt(task, deps_text, state.requirement)

            # ── TDD mode: inject pre-generated tests as target ──
            if state.tdd_mode and state.unit_test_output:
                tests_ctx = fmt_tests_for_code_dev(state.unit_test_output)
                if tests_ctx:
                    prompt += (
                        f"\n\n## 预生成测试用例（TDD 模式）\n"
                        f"以下测试用例已根据验收标准生成，请编写能通过这些测试的代码：\n"
                        f"{tests_ctx}"
                    )

            rag_ctx = ""
            if nctx.inject_rag_context:
                rag_ctx = await nctx.inject_rag_context(
                    f"{state.requirement} {task.get('description', '')} {task.get('phase', '')}",
                    "code_dev",
                )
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
            if check_empty_output(output.raw_json, "code_dev_agent"):
                continue

            task_files = output.raw_json.get("files", [])

            # AST syntax gate (shared utility)
            await apply_ast_gate(task_files, nctx, state.task_id, "code_dev_agent", "code")

            all_files.extend(task_files)
            update_completed_cache(completed, task_files, task.get("task_id", "?"))

        confidence = 0.85 if all_files else 0.3
        return {
            "code_dev_output": {
                "files": all_files,
                "summary": f"Generated {len(all_files)} file(s) across {len(sub_tasks)} task(s)",
            },
            "agent_confidences": {**state.agent_confidences, "code_dev_agent": confidence},
            "current_stage": "code_dev_done",
            "node_timings": {**state.node_timings, NODE_NAME: round(time.time() - t0, 3)},
        }
    except Exception as exc:
        return error_result(exc, NODE_NAME)
