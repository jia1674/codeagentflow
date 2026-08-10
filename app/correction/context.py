from __future__ import annotations

import logging
from typing import Any

from app.orchestration.state import (
    FIX_TYPE_INJECTION_TARGETS,
    CorrectionInstruction,
    FixScope,
    FixType,
)

logger = logging.getLogger(__name__)


def build_correction_note(state: Any, agent_role: str) -> str:
    """Build a structured correction note for the target agent role."""
    text = getattr(state, "correction_input", None) or getattr(state, "hitl_input", None)
    if not text:
        return ""

    instruction = coerce_instruction(getattr(state, "correction_instruction", None))
    targets = target_agent_roles(instruction)
    if instruction.fix_type != FixType.GENERAL and agent_role not in targets:
        return ""

    sections = [
        "## 修正任务上下文",
        "",
        "### 1. 用户修正指令",
        f"- 修正类型: `{instruction.fix_type.value}`",
        f"- 修正范围: `{instruction.fix_scope.value}`",
        f"- 优先级: `{instruction.priority}`",
        f"- 指令: {text}",
    ]
    if instruction.target_file:
        target = f"{instruction.target_file}"
        if instruction.target_line is not None:
            target += f":{instruction.target_line}"
        sections.append(f"- 指定位置: `{target}`")

    evidence = collect_correction_evidence(state)
    sections.extend(["", "### 2. 失败证据"])
    if evidence:
        sections.extend(f"- {item}" for item in evidence[:12])
    else:
        sections.append("- 暂无结构化失败证据；请严格依据用户修正指令和当前上下文最小化修改。")

    history = collect_correction_history(state)
    if history:
        sections.extend(["", "### 3. 历史修正"])
        sections.extend(f"- {item}" for item in history[:5])

    sections.extend([
        "",
        "### 4. 修改边界",
        *agent_boundary_rules(agent_role, instruction),
        "",
        "### 5. 输出与验证要求",
        *verification_rules(agent_role, instruction),
    ])
    return "\n".join(sections)


def coerce_instruction(value: Any) -> CorrectionInstruction:
    if isinstance(value, CorrectionInstruction):
        return value
    if isinstance(value, dict):
        try:
            return CorrectionInstruction(**value)
        except Exception:
            logger.warning("CorrectionInstruction coerce from dict failed, using default", exc_info=True)
            return CorrectionInstruction()
    return CorrectionInstruction()


def target_agent_roles(instruction: CorrectionInstruction) -> list[str]:
    return FIX_TYPE_INJECTION_TARGETS.get(
        instruction.fix_type,
        FIX_TYPE_INJECTION_TARGETS[FixType.GENERAL],
    )


def collect_correction_evidence(state: Any) -> list[str]:
    evidence: list[str] = []

    # Priority 1: runtime/test failures are the strongest repair signal.
    test_results = getattr(state, "test_results", None) or {}
    if test_results:
        evidence.append(
            f"测试结果: passed={test_results.get('passed', 0)}, failed={test_results.get('failed', 0)}, "
            f"errors={test_results.get('errors', 0)}, total={test_results.get('total', 0)}"
        )
        for failure in test_results.get("failures", [])[:3]:
            evidence.append(f"pytest 失败: {str(failure)[:360]}")

    # Priority 2: contract errors indicate the previous agent output was not consumable.
    evidence.extend(collect_contract_errors(state))

    # Priority 3: high/critical security and correctness blockers.
    scan = getattr(state, "static_scan_output", None) or {}
    issues = scan.get("issues", [])
    severe = [i for i in issues if i.get("severity") in ("critical", "high")]
    non_severe = [i for i in issues if i.get("severity") not in ("critical", "high")]
    for issue in (severe + non_severe)[:5]:
        evidence.append(
            f"扫描[{issue.get('severity', '?')}/{issue.get('rule', '?')}]: "
            f"{issue.get('file', '?')}:{issue.get('line', '?')} - {str(issue.get('message', ''))[:240]}"
        )

    # Priority 4: human-review blocking items.
    review = getattr(state, "code_review_output", None) or {}
    for item in review.get("must_fix", [])[:5]:
        line = f":{item.get('line')}" if item.get("line") else ""
        evidence.append(
            f"评审必改[{item.get('level', 'high')}]: {item.get('file', '?')}{line} - "
            f"{str(item.get('reason', ''))[:260]}"
        )

    # Priority 5: arbitration explains the selected route and suggested fix.
    arbitration = getattr(state, "arbitration_report", None) or {}
    if arbitration:
        evidence.append(
            f"仲裁: level={arbitration.get('level', '-')}, next_action={arbitration.get('next_action', '-')}, "
            f"severity={arbitration.get('total_severity', '-')}"
        )
        if arbitration.get("suggested_fix"):
            evidence.append(f"仲裁建议: {str(arbitration.get('suggested_fix'))[:300]}")
        for conflict in arbitration.get("conflicts", [])[:4]:
            evidence.append(
                f"冲突[{conflict.get('type', '?')} severity={conflict.get('severity', '?')}]: "
                f"{str(conflict.get('detail', ''))[:260]}"
            )

    # Priority 6: delivery package self-check and broad node error.
    delivery = getattr(state, "delivery_self_check", None) or {}
    for issue in delivery.get("issues", [])[:5]:
        evidence.append(f"交付自检: {str(issue)[:260]}")

    error_info = getattr(state, "error_info", None) or {}
    if error_info:
        msg = (
            f"错误: {error_info.get('code', 'UNKNOWN')}@{error_info.get('stage', '?')} - "
            f"{str(error_info.get('message', ''))[:240]}"
        )
        # Include the actionable hint so the target agent knows *how* to recover
        hint = error_info.get("hint", "")
        if hint:
            msg += f"\n修复建议: {hint}"
        evidence.append(msg)

    return evidence


def collect_contract_errors(state: Any) -> list[str]:
    result: list[str] = []
    outputs = [
        ("planning_agent", getattr(state, "planning_output", None)),
        ("code_dev_agent", getattr(state, "code_dev_output", None)),
        ("unit_test_agent", getattr(state, "unit_test_output", None)),
        ("static_scan_agent", getattr(state, "static_scan_output", None)),
        ("code_review_agent", getattr(state, "code_review_output", None)),
        ("doc_gen_agent", getattr(state, "doc_gen_output", None)),
    ]
    for role, output in outputs:
        if isinstance(output, dict):
            for err in output.get("contract_errors", [])[:3]:
                result.append(f"契约错误[{role}]: {str(err)[:260]}")
    return result


def collect_correction_history(state: Any) -> list[str]:
    history = getattr(state, "correction_history", []) or []
    result = []
    for record in history[-3:]:
        if isinstance(record, dict):
            text = record.get("input_text", "")
            diff = record.get("diff_summary", "")
            round_index = record.get("round_index", "?")
        else:
            text = getattr(record, "input_text", "")
            diff = getattr(record, "diff_summary", "")
            round_index = getattr(record, "round_index", "?")
        if text or diff:
            result.append(f"round {round_index}: {text[:160]} | diff={diff or '未记录'}")
    return result


def agent_boundary_rules(agent_role: str, instruction: CorrectionInstruction) -> list[str]:
    common = [
        "- 只修改与失败证据和用户指令直接相关的内容。",
        "- 保留无关文件、无关函数、已有 API 兼容行为。",
        "- 如果无法判断，应缩小修改范围并在 summary/建议中说明假设。",
    ]
    by_role = {
        "code_dev_agent": [
            "- 只输出需要新增或修改的代码/配置文件，格式必须为 `files=[{path, content}]`。",
            "- 不要重写整个项目；优先最小 diff 修复指定文件、指定函数或指定错误。",
            "- 修复测试失败时优先修业务逻辑，除非证据明确表明测试本身错误。",
        ],
        "unit_test_agent": [
            "- 只输出 pytest 测试文件，不修改业务代码。",
            "- 测试应覆盖失败证据中的边界条件和回归场景。",
        ],
        "static_scan_agent": [
            "- 只输出扫描问题和修复建议，不生成代码。",
            "- 对已修复项不要重复报告；保留仍可复现的问题。",
        ],
        "code_review_agent": [
            "- 只输出评审意见和 must_fix，不直接生成代码。",
            "- must_fix 仅放阻塞性功能、安全或严重质量问题。",
        ],
        "doc_gen_agent": [
            "- 只更新交付文档，不修改代码、测试或扫描结果。",
        ],
        "arbitration_agent": [
            "- 只判断是否收敛、是否继续 fix_once 或升级 HITL。",
        ],
    }
    if instruction.fix_scope in (FixScope.DOC_ONLY, FixScope.CONFIG):
        common.append("- 当前修正范围不应触发全量代码重写。")
    return common + by_role.get(agent_role, [])


def verification_rules(agent_role: str, instruction: CorrectionInstruction) -> list[str]:
    rules = [
        "- 输出前确认修正是否直接对应失败证据。",
        "- 避免空 diff；如果不需要修改，应明确说明原因而不是伪造变更。",
    ]
    if agent_role == "code_dev_agent":
        rules.extend([
            "- 生成代码不得包含 `raise NotImplementedError`、函数体 `pass` 或函数体 `...` 占位。",
            "- 非 Python 文件可以输出，但路径必须是项目相对路径。",
        ])
    elif agent_role == "unit_test_agent":
        rules.append("- 每个新增测试函数至少包含一个 assert。")
    elif agent_role == "arbitration_agent":
        rules.append("- 同一问题连续未变化时，应提高严重度并倾向 HITL。")
    return rules
