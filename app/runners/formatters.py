"""Prompt-building and output-formatting helpers.

Extracted from app.orchestration.graph.  Each function turns one slice of
GlobalState into a string for injection into an LLM prompt.
"""

from __future__ import annotations

from typing import Any


def fmt_code(state, delta_only: bool = False) -> str:
    """Format generated code files as a single string for prompt injection."""
    data = state.code_dev_output or {}
    files = data.get("files", [])
    if not files:
        # TDD mode: code hasn't been generated yet
        if getattr(state, "tdd_mode", False):
            return "（代码尚未生成，请仅基于验收标准编写测试。测试应覆盖所有验收条件中的预期行为。）"
        return str(data)[:3000]

    if delta_only:
        prev_data = state.code_dev_output_prev or {}
        prev_map = {f.get("path", ""): f.get("content", "") for f in prev_data.get("files", [])}
        changed = [
            f for f in files
            if f.get("path") not in prev_map or f.get("content") != prev_map.get(f.get("path"))
        ]
        if not changed:
            return "（本轮无文件变更，基于上一轮扫描结果）"
        files = changed

    parts = []
    for f in files:
        parts.append(f"// {f.get('path', '')}\n{f.get('content', '')}")
    return "\n\n".join(parts)[:4000]


def fmt_plan(state) -> str:
    """Format planning output as markdown for prompt injection."""
    data = state.planning_output or {}
    subs = data.get("sub_tasks", [])
    if not subs:
        return str(data)[:2000]
    lines = []
    lines.append(f"## 架构说明\n{data.get('architecture_notes', 'N/A')}")
    lines.append("\n## 数据模型")
    for m in data.get("data_models", []):
        lines.append(f"- {m}")
    lines.append("\n## API 端点")
    for e in data.get("api_endpoints", []):
        lines.append(f"- {e}")
    lines.append(f"\n## 子任务清单 ({len(subs)} 项)")
    for s in subs:
        deps = s.get("dependencies", [])
        dep_str = f" [依赖: {', '.join(deps)}]" if deps else ""
        files = (s.get("files_to_create", []) or []) + (s.get("files_to_modify", []) or [])
        symbols = s.get("key_symbols", [])
        lines.append(f"\n### {s.get('task_id', '?')} [{s.get('phase', '')}]{dep_str}")
        lines.append(f"  {s.get('description', '')}")
        lines.append(f"  文件: {', '.join(files) if files else 'N/A'}")
        lines.append(f"  符号: {', '.join(symbols) if symbols else 'N/A'}")
        lines.append(f"  验收: {s.get('acceptance', 'N/A')}")
    return "\n".join(lines)[:5000]


def fmt_scan(state) -> str:
    """Format static scan results for prompt injection."""
    data = state.static_scan_output or {}
    issues = data.get("issues", [])
    if not issues:
        return data.get("summary", str(data))[:1000]
    lines = [data.get("summary", "")]
    for i in issues:
        lines.append(
            f"  [{i.get('severity', '')}] {i.get('file', '')}:{i.get('line', '')}"
            f" — {i.get('message', '')}"
        )
    return "\n".join(lines)[:2000]


def fmt_review(state) -> str:
    """Format code review results for prompt injection."""
    data = state.code_review_output or {}
    reviews = data.get("reviews", [])
    must_fix = data.get("must_fix", [])
    lines = [f"总评分: {data.get('overall_score', 'N/A')}"]
    if must_fix:
        lines.append(f"\n必修复项 ({len(must_fix)}):")
        for m in must_fix:
            line_info = f":{m.get('line', '')}" if m.get('line') else ""
            lines.append(
                f"  [{m.get('level', 'high')}] {m.get('file', '')}{line_info}"
                f" — {m.get('reason', '')}"
            )
    if reviews:
        lines.append(f"\n评审意见 ({len(reviews)}):")
        for r in reviews:
            line_info = f":{r.get('line', '')}" if r.get('line') else ""
            lines.append(
                f"  [{r.get('dimension', '')}] {r.get('level', '')}:{line_info}"
                f" {r.get('comment', '')}"
            )
            sug = r.get('suggestion', '')
            if sug:
                lines.append(f"    建议: {sug}")
    if not reviews and not must_fix:
        lines.append("（无评审意见）")
    return "\n".join(lines)[:3000]


def fmt_acceptance(state) -> str:
    """Extract acceptance criteria from planning output for test generation."""
    data = state.planning_output or {}
    subs = data.get("sub_tasks", [])
    if not subs:
        return "（无验收标准）"
    lines = []
    for s in subs:
        tid = s.get("task_id", "?")
        phase = s.get("phase", "")
        acceptance = s.get("acceptance", "")
        if acceptance:
            lines.append(f"- [{tid}] {phase}: {acceptance}")
    return "\n".join(lines) if lines else "（无验收标准）"


def fmt_test_results(state) -> str:
    """Format test execution results for injection into downstream prompts."""
    tr = state.test_results
    if not tr:
        return ""
    if tr.get("skipped"):
        return f"\n\n[测试执行] {tr.get('reason', 'pytest 未安装，测试未实际运行')}"
    if tr.get("mock"):
        return "\n\n[测试执行] Mock 模式 — 测试模拟全部通过"
    status = (
        "✅ 全部通过"
        if tr.get("all_passed")
        else f"❌ {tr.get('failed', 0)} 失败, {tr.get('errors', 0)} 错误"
    )
    lines = [
        f"\n\n[测试执行结果] {status}",
        f"通过: {tr.get('passed', 0)} | 失败: {tr.get('failed', 0)}"
        f" | 错误: {tr.get('errors', 0)} | 总计: {tr.get('total', 0)}",
    ]
    failures = tr.get("failures", [])
    if failures:
        lines.append("\n失败详情（前 3 条）:")
        for i, fb in enumerate(failures[:3], 1):
            # Phase 7: fb is a structured dict {raw, error_type, traces, file, line, function}
            # Fall back to str() for backward-compat with old string-format failures
            text = fb.get("raw", None) if isinstance(fb, dict) else None
            if text is None:
                text = str(fb)
            lines.append(f"\n--- 失败 {i} ---\n{text[:600]}")
    return "\n".join(lines)


def fmt_tool_results(tool_output: dict | None) -> str:
    """Format tool scan results (ruff + bandit) for injection into static scan prompt."""
    if not tool_output:
        return "（未运行外部工具扫描，本次结果由 LLM 预测）"
    parts = []
    ruff = tool_output.get("ruff", "")
    bandit = tool_output.get("bandit", "")
    if ruff:
        parts.append(f"### ruff check\n```\n{ruff[:3000]}\n```")
    if bandit:
        parts.append(f"### bandit\n```\n{bandit[:3000]}\n```")
    return "\n\n".join(parts) if parts else "（未运行外部工具扫描，本次结果由 LLM 预测）"


# ── Sequential code generation helpers ──


def init_completed_cache(plan: dict) -> dict[str, dict]:
    """Build a lookup cache: task_id → {symbols, files, snippets}."""
    cache: dict[str, dict] = {}
    for t in plan.get("sub_tasks", []):
        cache[t.get("task_id", "?")] = {
            "symbols": list(t.get("key_symbols", []) or []),
            "files": (t.get("files_to_create", []) or []) + (t.get("files_to_modify", []) or []),
            "snippets": [],
        }
    return cache


def deps_summary(completed: dict, dep_ids: list) -> str:
    """Build a compact summary of already-completed dependency tasks."""
    if not dep_ids or not completed:
        return "（无前置依赖）"
    lines = []
    for did in dep_ids:
        info = completed.get(did, {})
        files = info.get("files", [])
        symbols = info.get("symbols", [])
        snippets = info.get("snippets", [])
        lines.append(f"### 已完成任务 {did}")
        if files:
            lines.append(f"文件: {', '.join(files)}")
        if symbols:
            lines.append(f"已定义符号: {', '.join(symbols)}")
        if snippets:
            for s in snippets[-3:]:  # Last 3 snippets only
                lines.append(f"```python\n{s[:600]}\n```")
        lines.append("")
    return "\n".join(lines)


def update_completed_cache(completed: dict, task_files: list, task_id: str) -> None:
    """Record generated files into the cache for downstream tasks."""
    if task_id not in completed:
        return
    for f in task_files:
        content = f.get("content", "")
        completed[task_id]["snippets"].append(
            f"{f.get('path', '')}:\n{content[:1000]}"
        )


def build_task_prompt(task: dict, deps_summary_text: str, requirement: str) -> str:
    """Build a single-task prompt for the code dev agent."""
    tid = task.get("task_id", "?")
    phase = task.get("phase", "")
    description = task.get("description", "")
    acceptance = task.get("acceptance", "")
    files = (task.get("files_to_create", []) or []) + (task.get("files_to_modify", []) or [])
    symbols = task.get("key_symbols", [])

    lines = [
        f"## 当前任务：{tid} - {phase}",
        "",
        description,
        "",
        f"验收标准：{acceptance}",
        f"需要创建的文件：{', '.join(files) if files else '见描述'}",
        f"需要声明的符号：{', '.join(symbols) if symbols else '见描述'}",
        "",
        "## 已完成代码摘要",
        deps_summary_text,
        "## 原始需求",
        requirement,
    ]
    return "\n".join(lines)


def fmt_tests_for_code_dev(unit_test_output: dict | None) -> str:
    """Format pre-generated test cases as prompt context for code_dev in TDD mode."""
    if not unit_test_output:
        return "（无预生成测试用例）"
    tests = unit_test_output.get("tests", [])
    if not tests:
        return "（无预生成测试用例）"
    parts = []
    for t in tests:
        path = t.get("path", "untitled_test.py")
        content = t.get("content", "")
        parts.append(f"### {path}\n```python\n{content[:2000]}\n```")
    return "\n\n".join(parts)[:4000]


def collect_outputs(state) -> list:
    """Build AgentOutput list from state for arbitration."""
    from app.agents.base import AgentOutput

    outputs = []
    role_map = [
        ("planning_agent", state.planning_output),
        ("code_dev_agent", state.code_dev_output),
        ("unit_test_agent", state.unit_test_output),
        ("static_scan_agent", state.static_scan_output),
        ("code_review_agent", state.code_review_output),
    ]
    for role, data in role_map:
        if data:
            outputs.append(AgentOutput(
                agent_role=role,
                output_content=data,
                confidence=state.agent_confidences.get(role, 0.7),
                raw_json=data,
            ))
    return outputs
