"""Clarify nodes — two-node pipeline for requirement clarification via HITL.

Node 1 (clarify): generates 2-4 questions via LLM. Runs immediately.
Node 2 (clarify_confirm): HITL checkpoint. Pauses for user response, then
                         enriches the requirement with Q&A and routes to planning.
"""

from __future__ import annotations

import logging
import time

from app.orchestration.nodes.base import (
    NodeContext,
    execute_agent_with_retry,
    error_result,
)
from app.orchestration.state import GlobalState

logger = logging.getLogger(__name__)
NODE_NAME_CLARIFY = "clarify"
NODE_NAME_CONFIRM = "clarify_confirm"


# ── Node 1: generate questions (runs immediately, no interrupt) ──


async def node_clarify(nctx: NodeContext, state: GlobalState) -> dict:
    """Generate clarification questions from the raw requirement.

    Does NOT pause — the generated questions flow to the clarify_confirm
    node which is gated by interrupt_before.
    """
    if state.error:
        return {}

    t0 = time.time()

    # ── Mock mode: skip clarification ──
    if state.mock_mode != "off":
        return {
            "clarification_confirmed": True,
            "clarification_active": False,
            "current_stage": "clarification_skipped",
            "node_timings": {**state.node_timings, NODE_NAME_CLARIFY: round(time.time() - t0, 3)},
        }

    try:
        agent = nctx.agents.get("clarify_agent")
        if agent is None:
            logger.warning("clarify: no clarify_agent in nctx, auto-proceeding")
            return {
                "clarification_confirmed": True,
                "clarification_active": False,
                "current_stage": "clarification_skipped",
                "node_timings": {**state.node_timings, NODE_NAME_CLARIFY: round(time.time() - t0, 3)},
            }

        prompt = (
            f"## 用户需求\n{state.requirement}\n\n"
            f"请分析以上需求的模糊点，生成 2-4 个澄清问题。"
        )
        output = await execute_agent_with_retry(
            agent, state.task_id, state.requirement, prompt, NODE_NAME_CLARIFY, max_retries=2,
        )

        questions = output.raw_json.get("questions", []) if output else []
        analysis = output.raw_json.get("analysis", "") if output else ""

        if not questions:
            # Requirement was detailed enough — skip clarification
            return {
                "clarification_questions": [],
                "clarification_confirmed": True,
                "clarification_active": False,
                "current_stage": "clarification_skipped",
                "agent_confidences": {
                    **state.agent_confidences,
                    "clarify_agent": output.confidence if output else 1.0,
                },
                "node_timings": {**state.node_timings, NODE_NAME_CLARIFY: round(time.time() - t0, 3)},
            }

        logger.info(
            f"clarify: generated {len(questions)} question(s) for {state.task_id}: {analysis}"
        )
        return {
            "clarification_questions": questions,
            "clarification_active": True,
            "current_stage": "clarification_waiting",
            "agent_confidences": {
                **state.agent_confidences,
                "clarify_agent": output.confidence if output else 1.0,
            },
            "node_timings": {**state.node_timings, NODE_NAME_CLARIFY: round(time.time() - t0, 3)},
        }

    except Exception as exc:
        # Graceful degradation: on failure, skip clarification
        logger.warning(f"clarify: LLM call failed, auto-proceeding: {exc}")
        return {
            "clarification_confirmed": True,
            "clarification_questions": [],
            "clarification_active": False,
            "current_stage": "clarification_failed",
            "clarify_error": str(exc)[:500],
            "node_timings": {**state.node_timings, NODE_NAME_CLARIFY: round(time.time() - t0, 3)},
        }


# ── Node 2: confirm HITL checkpoint (pauses via interrupt_before) ──


async def node_clarify_confirm(nctx: NodeContext, state: GlobalState) -> dict:
    """Process the user's clarification answers and enrich the requirement.

    This node is gated by interrupt_before, so it only executes after the
    human has provided input via resume().
    """
    t0 = time.time()

    # Already processed or skipped
    if state.clarification_confirmed:
        return {
            "clarification_active": False,
            "current_stage": "clarification_resolved",
        }

    # Check if human has provided input
    clarification_text = (state.clarification_input or "").strip()

    if not clarification_text:
        # User confirmed without answers — proceed with original requirement
        logger.info(f"clarify_confirm: no answers provided for {state.task_id}, using original requirement")
        return {
            "clarification_confirmed": True,
            "clarification_active": False,
            "current_stage": "clarification_resolved",
            "node_timings": {**state.node_timings, NODE_NAME_CONFIRM: round(time.time() - t0, 3)},
        }

    # Build enriched requirement
    enriched = _build_enriched_requirement(state)

    logger.info(f"clarify_confirm: enriched requirement for {state.task_id}")
    return {
        "requirement": enriched,
        "clarification_confirmed": True,
        "clarification_active": False,
        "current_stage": "clarification_resolved",
        "node_timings": {**state.node_timings, NODE_NAME_CONFIRM: round(time.time() - t0, 3)},
    }


def _build_enriched_requirement(state: GlobalState) -> str:
    """Interleave original requirement with clarification Q&A."""
    answers = (state.clarification_input or "").strip()
    questions = state.clarification_questions or []

    parts = [state.requirement]
    if questions:
        parts.append("\n## 需求澄清（用户补充）")
        for q in questions:
            q_text = q if isinstance(q, str) else q.get("question", str(q))
            parts.append(f"- Q: {q_text}")
        parts.append(f"- A: {answers}")
        parts.append("\n请基于以上澄清后的需求进行规划。")

    return "\n".join(parts)
