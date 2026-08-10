"""Agent output self-check — rule-based validators + optional LLM-as-Judge sampling."""

from __future__ import annotations

import ast
import logging
import random
import re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# Sampling rate for LLM semantic check (0.0–1.0).
# 0.20 = 20% of passed rule-based checks also get a semantic review.
_LLM_SEMANTIC_SAMPLE_RATE: float = 0.20


@dataclass
class AgentSelfCheckResult:
    passed: bool
    retryable: bool = False
    issues: list[str] = field(default_factory=list)

    def feedback(self) -> str:
        if not self.issues:
            return ""
        lines = [
            "上一次输出未通过 Agent 自检，请修正后重新输出。",
            "只输出满足当前 Agent 职责和 JSON 契约的内容，不要输出解释文字。",
            "",
            "自检问题：",
        ]
        lines.extend(f"- {issue}" for issue in self.issues)
        return "\n".join(lines)


def check_agent_output(role: str, payload: Any) -> AgentSelfCheckResult:
    """Run role-specific output checks after schema normalization.

    Uses the unified ``AgentDescriptor`` registry so the self-checker is
    guaranteed to match the role's system prompt and output schema.
    """
    issues: list[str] = []

    if not isinstance(payload, dict) or payload == {}:
        return AgentSelfCheckResult(False, True, [f"{role} 输出必须是非空 JSON object"])

    contract_errors = payload.get("contract_errors", [])
    if contract_errors:
        issues.extend(f"输出契约错误：{err}" for err in contract_errors[:5])

    from app.agents.registry import get_agent_registry
    desc = get_agent_registry().get(role)
    if desc is not None and desc.self_checker is not None:
        issues.extend(desc.self_checker(payload))

    return AgentSelfCheckResult(
        passed=not issues,
        retryable=bool(issues),
        issues=issues,
    )


# ── LLM-as-Judge: semantic sampling for rule-check-passed outputs ──

# Compact semantic-check prompts per role.  These are designed to fit in
# ~200 tokens so the check is cheap enough for 20% sampling.
_SEMANTIC_CHECK_PROMPTS: dict[str, str] = {
    "code_dev_agent": (
        "You are a code review assistant. Look at this agent output and answer "
        "YES or NO: does the code plausibly implement the requested functionality? "
        "Answer with ONLY 'YES' or 'NO' followed by a one-sentence reason.\n\n"
    ),
    "planning_agent": (
        "You are a planning reviewer. Look at this task plan and answer YES or NO: "
        "are the sub-tasks logically ordered and complete? "
        "Answer with ONLY 'YES' or 'NO' followed by a one-sentence reason.\n\n"
    ),
    "unit_test_agent": (
        "You are a test reviewer. Look at these test cases and answer YES or NO: "
        "do they actually test meaningful behavior (not just assert True)? "
        "Answer with ONLY 'YES' or 'NO' followed by a one-sentence reason.\n\n"
    ),
    "static_scan_agent": (
        "You are a security reviewer. Look at this scan report and answer YES or NO: "
        "are the reported issues plausible (not false positives)? "
        "Answer with ONLY 'YES' or 'NO' followed by a one-sentence reason.\n\n"
    ),
    "code_review_agent": (
        "You are a review auditor. Look at this code review and answer YES or NO: "
        "are the findings specific and actionable (not vague)? "
        "Answer with ONLY 'YES' or 'NO' followed by a one-sentence reason.\n\n"
    ),
}

_DEFAULT_SEMANTIC_PROMPT = (
    "You are a quality auditor. Look at this agent output and answer YES or NO: "
    "does it look semantically correct and complete? "
    "Answer with ONLY 'YES' or 'NO' followed by a one-sentence reason.\n\n"
)


async def semantic_check_output(
    role: str,
    payload: dict,
    llm_manager,  # LLMManager instance
) -> list[str]:
    """Run an LLM-based semantic quality check on agent output.

    This is intended as a **sampling** pass — only called for ~20% of
    rule-check-passed outputs to catch semantic issues that AST/regex
    validators miss (e.g. code that parses but doesn't implement the
    requirement).

    Returns a list of issue strings (empty = passed).
    """
    if llm_manager is None:
        return []

    # Build a compact representation of the output
    payload_summary = _summarize_for_semantic_check(role, payload)
    if not payload_summary:
        return []

    system_prompt = _SEMANTIC_CHECK_PROMPTS.get(role, _DEFAULT_SEMANTIC_PROMPT)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": payload_summary[:2000]},
    ]

    try:
        content, _ = await llm_manager.chat(
            messages,
            provider=None,  # use default
            temperature=0.0,
            max_tokens=64,
            agent_role=f"{role}_semantic_check",
        )
        content_upper = content.strip().upper()
        if content_upper.startswith("NO"):
            reason = content[2:].strip().lstrip(",.-:; ")
            logger.info("LLM semantic check failed for %s: %s", role, reason[:200])
            return [f"语义检查未通过: {reason[:200]}"]
        return []
    except Exception:
        logger.debug("LLM semantic check skipped for %s (LLM unavailable)", role)
        return []


def should_semantic_check() -> bool:
    """Return True for ~20% of calls — controls sampling rate."""
    return random.random() < _LLM_SEMANTIC_SAMPLE_RATE


def _summarize_for_semantic_check(role: str, payload: dict) -> str:
    """Build a compact text summary of agent output for the semantic checker."""
    if role == "code_dev_agent":
        files = payload.get("files", [])
        snippets = []
        for f in files[:3]:
            path = f.get("path", "")
            content = str(f.get("content", ""))[:400]
            snippets.append(f"File: {path}\n{content}")
        return "\n\n".join(snippets) or str(payload)[:1000]
    if role == "planning_agent":
        tasks = payload.get("sub_tasks", [])
        lines = [f"Confidence: {payload.get('confidence', '?')}"]
        for t in tasks[:5]:
            lines.append(f"- {t.get('task_id','?')}: {str(t.get('description',''))[:200]}")
        return "\n".join(lines)
    # Generic: send the JSON as text
    import json as _json
    return _json.dumps(payload, ensure_ascii=False, default=str)[:2000]


def _check_planning(payload: dict) -> list[str]:
    issues: list[str] = []
    tasks = payload.get("sub_tasks", [])
    if not isinstance(tasks, list):
        return ["planning_agent 的 sub_tasks 必须是数组"]

    confidence = _as_float(payload.get("confidence"), 0.7)
    if not tasks and confidence >= 0.2:
        issues.append("planning_agent 需要输出至少一个 sub_task；只有需求不可编码且低置信度时才允许为空")

    seen: set[str] = set()
    expected_order = 1
    for index, task in enumerate(tasks, 1):
        if not isinstance(task, dict):
            issues.append(f"sub_tasks[{index}] 必须是 object")
            continue
        task_id = str(task.get("task_id") or "").strip()
        if not task_id:
            issues.append(f"sub_tasks[{index}] 缺少 task_id")
        elif task_id in seen:
            issues.append(f"task_id 重复：{task_id}")
        files = (task.get("files_to_create") or []) + (task.get("files_to_modify") or [])
        if not files:
            issues.append(f"{task_id or f'sub_tasks[{index}]'} 缺少 files_to_create/files_to_modify")
        if not task.get("description"):
            issues.append(f"{task_id or f'sub_tasks[{index}]'} 缺少 description")
        if not task.get("acceptance"):
            issues.append(f"{task_id or f'sub_tasks[{index}]'} 缺少 acceptance")
        order = task.get("order")
        if order != expected_order:
            issues.append(f"{task_id or f'sub_tasks[{index}]'} 的 order 应为 {expected_order}")
        for dep in task.get("dependencies") or []:
            if dep not in seen:
                issues.append(f"{task_id or f'sub_tasks[{index}]'} 依赖未定义或未按拓扑顺序出现：{dep}")
        if task_id:
            seen.add(task_id)
        expected_order += 1
    return issues


def _check_code_dev(payload: dict) -> list[str]:
    issues: list[str] = []
    files = payload.get("files", [])
    if not isinstance(files, list) or not files:
        return ["code_dev_agent 必须输出至少一个代码文件到 files，格式为 files=[{path, content}]"]

    for file in files:
        path = str(file.get("path") or "")
        content = str(file.get("content") or "")
        if not path:
            issues.append("code_dev_agent 输出文件缺少 path")
        if not content.strip() and not path.endswith("__init__.py"):
            issues.append(f"{path or '<unknown>'} 内容为空")
        issues.extend(_placeholder_issues(path or "<unknown>", content))
    return issues


def _check_unit_test(payload: dict) -> list[str]:
    issues: list[str] = []
    tests = payload.get("tests", [])
    if not isinstance(tests, list) or not tests:
        coverage = _as_float(payload.get("coverage_estimate"), 0.0)
        if coverage >= 0.6:
            return ["unit_test_agent 声称覆盖率达标时必须输出 pytest 测试文件到 tests"]
        return []

    for test in tests:
        path = str(test.get("path") or "")
        content = str(test.get("content") or "")
        if not path:
            issues.append("unit_test_agent 输出测试缺少 path")
        if not path.startswith("tests/") and not path.startswith("test_"):
            issues.append(f"unit_test_agent 职责越界：测试文件应位于 tests/ 或 test_*.py：{path}")
        if "def test_" not in content and "async def test_" not in content:
            issues.append(f"{path or '<unknown>'} 缺少 pytest 测试函数")
        if "assert " not in content:
            issues.append(f"{path or '<unknown>'} 缺少 assert")
    return issues


def _check_static_scan(payload: dict) -> list[str]:
    issues = []
    if "issues" not in payload:
        issues.append("static_scan_agent 必须包含 issues 字段，干净结果也应为 []")
    if "files" in payload or "tests" in payload:
        issues.append("static_scan_agent 职责越界：不应生成代码文件或测试文件")
    return issues


def _check_code_review(payload: dict) -> list[str]:
    issues = []
    if "reviews" not in payload:
        issues.append("code_review_agent 必须包含 reviews 字段，干净结果也应为 []")
    if "must_fix" not in payload:
        issues.append("code_review_agent 必须包含 must_fix 字段，干净结果也应为 []")
    if "files" in payload or "tests" in payload:
        issues.append("code_review_agent 职责越界：不应生成代码文件或测试文件")
    return issues


def _check_doc_gen(payload: dict) -> list[str]:
    issues: list[str] = []
    sections = payload.get("sections", [])
    if not isinstance(sections, list) or not sections:
        return ["doc_gen_agent 必须输出 sections 文档块"]
    if "files" in payload or "tests" in payload or "issues" in payload:
        issues.append("doc_gen_agent 职责越界：不应生成代码、测试或扫描问题列表")
    return issues


def _check_arbitration(payload: dict) -> list[str]:
    issues = []
    if "next_action" not in payload:
        issues.append("arbitration_agent 必须包含 next_action")
    if "level" not in payload:
        issues.append("arbitration_agent 必须包含 level")
    if "files" in payload or "tests" in payload:
        issues.append("arbitration_agent 职责越界：不应生成代码文件或测试文件")
    return issues


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _placeholder_issues(path: str, content: str) -> list[str]:
    """Detect real placeholder implementation without flagging prose or string literals."""
    issues: list[str] = []
    for line_no, line in enumerate(content.splitlines(), 1):
        stripped = line.strip()
        if re.match(r"(?i)^#\s*(todo|fixme)\b", stripped):
            issues.append(f"{path}:{line_no} 含 TODO/FIXME 占位注释")
        if re.search(r"\braise\s+NotImplementedError\b", stripped):
            issues.append(f"{path}:{line_no} 含 raise NotImplementedError 占位实现")

    if not path.endswith(".py"):
        return issues

    try:
        tree = ast.parse(content)
    except SyntaxError:
        return issues

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = [item for item in node.body if not _is_docstring_expr(item)]
            if len(body) == 1 and isinstance(body[0], ast.Pass):
                issues.append(f"{path}:{body[0].lineno} {node.name} 仅包含 pass 占位")
            if len(body) == 1 and _is_ellipsis_expr(body[0]):
                issues.append(f"{path}:{body[0].lineno} {node.name} 仅包含 ... 占位")
        elif isinstance(node, ast.Raise) and _raises_not_implemented(node):
            issues.append(f"{path}:{node.lineno} 含 raise NotImplementedError 占位实现")
    return sorted(set(issues))


def _is_docstring_expr(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _is_ellipsis_expr(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and node.value.value is Ellipsis
    )


def _raises_not_implemented(node: ast.Raise) -> bool:
    exc = node.exc
    if isinstance(exc, ast.Name):
        return exc.id == "NotImplementedError"
    if isinstance(exc, ast.Call):
        func = exc.func
        return isinstance(func, ast.Name) and func.id == "NotImplementedError"
    return False


ROLE_CHECKERS = {
    "planning_agent": _check_planning,
    "code_dev_agent": _check_code_dev,
    "unit_test_agent": _check_unit_test,
    "static_scan_agent": _check_static_scan,
    "code_review_agent": _check_code_review,
    "doc_gen_agent": _check_doc_gen,
    "arbitration_agent": _check_arbitration,
}
