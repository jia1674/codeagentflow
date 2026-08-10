"""Correction node — human-in-the-loop checkpoint for fix/hitl resolution."""

from __future__ import annotations

import json
import logging
import time

from app.orchestration.nodes.base import NodeContext
from app.orchestration.state import (
    CorrectionInstruction,
    CorrectionRecord,
    FixScope,
    FixType,
    GlobalState,
)

logger = logging.getLogger(__name__)

NODE_NAME = "correction"


async def node_correction(nctx: NodeContext, state: GlobalState) -> dict:
    waiting = state.correction_input is None and state.hitl_input is None

    result: dict = {
        "correction_active": waiting,
        "current_stage": "correction_waiting" if waiting else "correction_resolved",
    }

    if not waiting:
        # Just resumed — take pre-correction snapshot on first correction round
        if not state.correction_snapshot and nctx.take_snapshot:
            result["correction_snapshot"] = nctx.take_snapshot(state)

        # Parse structured instruction, preserving API-provided fix_type/fix_scope.
        instr = _resolve_correction_instruction(state)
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
        result["correction_history"] = [
            r.model_dump() if isinstance(r, CorrectionRecord) else r for r in history
        ]

        # On confirmation: finalize the last history record with "after" snapshot
        if state.correction_confirmed and history and nctx.take_snapshot and nctx.compute_diff_summary:
            last = history[-1]
            last.correction_snapshot_after = nctx.take_snapshot(state)
            last.diff_summary = nctx.compute_diff_summary(
                last.correction_snapshot_before,
                last.correction_snapshot_after,
            )
            result["correction_history"] = [
                r.model_dump() if isinstance(r, CorrectionRecord) else r for r in history
            ]
            # Clear snapshot for next potential cycle
            result["correction_snapshot"] = {}

    return result


def _resolve_correction_instruction(state: GlobalState) -> CorrectionInstruction:
    """Merge free-text parsing with explicit UI/API correction fields."""
    parsed = _parse_correction_instruction(
        state.correction_input or state.hitl_input or ""
    )
    explicit = _coerce_correction_instruction(state.correction_instruction)

    if explicit.fix_type != FixType.GENERAL or parsed.fix_type == FixType.GENERAL:
        parsed.fix_type = explicit.fix_type
    if explicit.target_file:
        parsed.target_file = explicit.target_file
    if explicit.target_line is not None:
        parsed.target_line = explicit.target_line
    parsed.action = explicit.action
    if explicit.priority != "medium" or parsed.priority == "medium":
        parsed.priority = explicit.priority
    parsed.fix_scope = (
        state.fix_scope if isinstance(state.fix_scope, FixScope) else FixScope(state.fix_scope)
    )
    if not parsed.instruction and explicit.instruction:
        parsed.instruction = explicit.instruction
    return parsed


def _coerce_correction_instruction(value) -> CorrectionInstruction:
    """Normalize a stored correction instruction from dict/model/empty values."""
    if isinstance(value, CorrectionInstruction):
        return value
    if isinstance(value, dict):
        try:
            return CorrectionInstruction(**value)
        except Exception:
            logger.warning("CorrectionInstruction parse from dict failed, using default", exc_info=True)
            return CorrectionInstruction()
    return CorrectionInstruction()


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
            logger.warning("Correction instruction JSON parse failed, falling back to heuristic", exc_info=True)
    # Heuristic parsing from free text
    ft = FixType.GENERAL
    lower = text.lower()
    # Weighted keywords: higher weight wins; eliminates order-dependency.
    # e.g. "优化安全配置" → SECURITY(10) beats PERFORMANCE(5).
    scored: dict[str, int] = {}
    for keyword, fix_type, weight in [
        ("sql注入", FixType.SECURITY, 10), ("xss", FixType.SECURITY, 10),
        ("安全", FixType.SECURITY, 10), ("漏洞", FixType.SECURITY, 10),
        ("注入", FixType.SECURITY, 10), ("csrf", FixType.SECURITY, 10),
        ("覆盖率", FixType.COVERAGE, 5), ("测试", FixType.COVERAGE, 5),
        ("coverage", FixType.COVERAGE, 5), ("边界", FixType.COVERAGE, 5),
        ("逻辑", FixType.LOGIC, 5), ("算法", FixType.LOGIC, 5),
        ("流程", FixType.LOGIC, 5),
        ("风格", FixType.STYLE, 5), ("命名", FixType.STYLE, 5),
        ("格式", FixType.STYLE, 5),
        ("性能", FixType.PERFORMANCE, 5), ("优化", FixType.PERFORMANCE, 5),
        ("效率", FixType.PERFORMANCE, 5),
    ]:
        if keyword in lower:
            scored[fix_type] = scored.get(fix_type, 0) + weight
    if scored:
        ft = max(scored, key=scored.get)
    priority = "high" if any(k in lower for k in ["严重", "critical", "urgent"]) else "medium"
    return CorrectionInstruction(
        fix_type=ft,
        instruction=text,
        priority=priority,
    )
