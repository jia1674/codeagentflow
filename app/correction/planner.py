"""Correction route preview and request normalization helpers."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.correction.context import collect_correction_evidence
from app.orchestration.state import (
    FIX_TYPE_INJECTION_TARGETS,
    FIX_TYPE_TARGET_NODE,
    CorrectionInstruction,
    FixScope,
    FixType,
)

NODE_LABELS = {
    "code_dev": "编码",
    "unit_test": "测试",
    "static_scan": "扫描",
    "code_review": "评审",
    "arbitration": "仲裁",
    "doc_package": "交付",
}

ROUTE_AFTER_TARGET = {
    "code_dev": ["code_dev", "unit_test", "static_scan", "code_review", "arbitration"],
    "unit_test": ["unit_test", "static_scan", "code_review", "arbitration"],
    "static_scan": ["static_scan", "arbitration"],
    "code_review": ["code_review", "arbitration"],
    "doc_package": ["doc_package"],
}


class CorrectionResumeRequest(BaseModel):
    """Structured body accepted by resume and preview endpoints."""

    correction_input: str = ""
    confirmed: bool = False
    fix_type: FixType | None = None
    fix_scope: FixScope = FixScope.FULL
    target_file: str | None = None
    target_line: int | None = Field(default=None, ge=1)
    priority: str = "medium"
    idempotency_key: str | None = None


def make_resume_request(
    payload: CorrectionResumeRequest | None,
    *,
    correction_input: str = "",
    confirmed: bool = False,
    fix_type: str = "",
    fix_scope: str = "full",
    hitl_input: str = "",
) -> CorrectionResumeRequest:
    """Merge JSON body with legacy query params, letting body values win."""

    if payload is not None:
        return payload

    resolved_type = FixType(fix_type) if fix_type else None
    resolved_scope = FixScope(fix_scope or "full")
    return CorrectionResumeRequest(
        correction_input=correction_input or hitl_input,
        confirmed=confirmed,
        fix_type=resolved_type,
        fix_scope=resolved_scope,
    )


def infer_fix_type(state: Any) -> FixType:
    """Infer a useful default from arbitration, test, scan, and review evidence."""

    report = getattr(state, "arbitration_report", None) or {}
    fix_plan = report.get("fix_plan") or {}
    target_node = fix_plan.get("target_node") if isinstance(fix_plan, dict) else ""
    if target_node == "code_dev":
        return FixType.LOGIC
    if target_node == "unit_test":
        return FixType.COVERAGE
    if target_node == "static_scan":
        return FixType.SECURITY
    if target_node == "code_review":
        return FixType.STYLE

    conflicts = report.get("conflicts", []) or []
    conflict_text = " ".join(
        f"{c.get('type', '')} {c.get('detail', '')}".lower()
        for c in conflicts
        if isinstance(c, dict)
    )
    if any(word in conflict_text for word in ("security", "vuln", "漏洞", "注入", "xss", "critical")):
        return FixType.SECURITY
    if any(word in conflict_text for word in ("coverage", "test", "测试", "覆盖")):
        return FixType.COVERAGE
    if any(word in conflict_text for word in ("style", "maintain", "lint", "风格")):
        return FixType.STYLE
    if any(word in conflict_text for word in ("performance", "slow", "性能", "耗时")):
        return FixType.PERFORMANCE

    test_results = getattr(state, "test_results", None) or {}
    if test_results.get("failed") or test_results.get("errors"):
        # ── Phase 5: infer fix_type from structured failure data ──
        failures: list[dict] = test_results.get("failures", [])
        if failures:
            error_types: dict[str, int] = {}
            for f in failures:
                if not isinstance(f, dict):
                    continue
                et = f.get("error_type", "unknown")
                error_types[et] = error_types.get(et, 0) + 1

            total = sum(error_types.values())
            if total > 0:
                dominant = max(error_types, key=error_types.get)
                ratio = error_types[dominant] / total

                if dominant == "AssertionError" and ratio >= 0.5:
                    return FixType.LOGIC
                elif dominant in ("ImportError", "ModuleNotFoundError"):
                    return FixType.LOGIC  # missing imports = logic error in generated code
                elif dominant in ("SyntaxError", "IndentationError"):
                    return FixType.GENERAL  # let agent self-heal syntax issues
                elif dominant in ("AttributeError", "TypeError", "NameError"):
                    return FixType.LOGIC  # runtime type/name errors
                else:
                    return FixType.LOGIC  # default for any test failure
        return FixType.LOGIC

    scan = getattr(state, "static_scan_output", None) or {}
    if any(i.get("severity") in ("critical", "high") for i in scan.get("issues", []) if isinstance(i, dict)):
        return FixType.SECURITY

    review = getattr(state, "code_review_output", None) or {}
    if review.get("must_fix"):
        return FixType.LOGIC

    return FixType.GENERAL


def correction_instruction_from_request(state: Any, request: CorrectionResumeRequest) -> CorrectionInstruction:
    fix_type = request.fix_type or infer_fix_type(state)
    return CorrectionInstruction(
        fix_type=fix_type,
        fix_scope=request.fix_scope,
        target_file=request.target_file,
        target_line=request.target_line,
        instruction=request.correction_input,
        priority=request.priority or "medium",
    )


def build_correction_plan(state: Any, request: CorrectionResumeRequest) -> dict[str, Any]:
    """Build a frontend-safe preview of how correction will resume."""

    instr = correction_instruction_from_request(state, request)
    if request.confirmed or instr.fix_scope in (FixScope.DOC_ONLY, FixScope.CONFIG):
        target_node = "doc_package"
    elif instr.fix_scope == FixScope.TEST_ONLY:
        target_node = "unit_test"
    else:
        target_node = FIX_TYPE_TARGET_NODE.get(instr.fix_type, "unit_test")

    rerun_nodes = ROUTE_AFTER_TARGET.get(target_node, ROUTE_AFTER_TARGET["unit_test"])
    skipped_nodes = [
        node
        for node in ["code_dev", "unit_test", "static_scan", "code_review", "arbitration", "doc_package"]
        if node not in rerun_nodes
    ]
    injected_agents = FIX_TYPE_INJECTION_TARGETS.get(instr.fix_type, FIX_TYPE_INJECTION_TARGETS[FixType.GENERAL])
    evidence = collect_correction_evidence(state)

    return {
        "confirmed": request.confirmed,
        "fix_type": instr.fix_type.value,
        "fix_scope": instr.fix_scope.value,
        "target_node": target_node,
        "target_label": NODE_LABELS.get(target_node, target_node),
        "rerun_nodes": rerun_nodes,
        "rerun_labels": [NODE_LABELS.get(node, node) for node in rerun_nodes],
        "skipped_nodes": skipped_nodes,
        "injected_agents": injected_agents,
        "evidence": evidence[:12],
        "target_file": instr.target_file,
        "target_line": instr.target_line,
        "priority": instr.priority,
        "warnings": correction_plan_warnings(instr),
    }


def correction_plan_warnings(instruction: CorrectionInstruction) -> list[str]:
    warnings: list[str] = []
    if instruction.fix_type == FixType.SECURITY and instruction.fix_scope in (FixScope.DOC_ONLY, FixScope.CONFIG):
        warnings.append("安全问题通常需要代码或扫描验证，仅更新文档/配置可能无法消除风险。")
    if instruction.fix_type == FixType.COVERAGE and instruction.fix_scope == FixScope.DOC_ONLY:
        warnings.append("测试覆盖问题选择仅更新文档后，不会新增或执行 pytest。")
    if instruction.fix_scope == FixScope.TEST_ONLY and instruction.fix_type in (FixType.SECURITY, FixType.PERFORMANCE):
        warnings.append("仅重新测试不会重新运行扫描节点，可能遗漏安全或性能验证。")
    return warnings
