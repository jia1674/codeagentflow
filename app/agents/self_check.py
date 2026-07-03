from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any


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
    """Run role-specific output checks after schema normalization."""
    issues: list[str] = []

    if not isinstance(payload, dict) or payload == {}:
        return AgentSelfCheckResult(False, True, [f"{role} 输出必须是非空 JSON object"])

    contract_errors = payload.get("contract_errors", [])
    if contract_errors:
        issues.extend(f"输出契约错误：{err}" for err in contract_errors[:5])

    checker = ROLE_CHECKERS.get(role)
    if checker:
        issues.extend(checker(payload))

    return AgentSelfCheckResult(
        passed=not issues,
        retryable=bool(issues),
        issues=issues,
    )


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
