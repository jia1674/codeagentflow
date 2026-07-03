from __future__ import annotations


def fmt_plan_md(data: dict) -> str:
    lines = ["# 规划文档\n"]
    lines.append(f"## 架构说明\n{data.get('architecture_notes', 'N/A')}\n")
    lines.append("## 技术栈\n{}\n".format(data.get("tech_stack_guess", "N/A")))
    lines.append("## 数据模型")
    for model in data.get("data_models", []):
        lines.append(f"- {model}")
    lines.append("")
    lines.append("## API 端点")
    for endpoint in data.get("api_endpoints", []):
        lines.append(f"- {endpoint}")
    lines.append("")
    lines.append(f"## 风险提示\n{data.get('risk_notes', '无')}\n")
    lines.append("## 子任务详情\n")
    for task in data.get("sub_tasks", []):
        deps = task.get("dependencies", [])
        dep_str = f" (依赖: {', '.join(deps)})" if deps else ""
        lines.append(f"### {task.get('task_id', '?')} — {task.get('phase', '')}{dep_str}")
        lines.append(f"\n**描述**: {task.get('description', '')}\n")
        lines.append(f"**创建文件**: {', '.join(task.get('files_to_create', [])) if task.get('files_to_create') else '无'}")
        lines.append(f"**修改文件**: {', '.join(task.get('files_to_modify', [])) if task.get('files_to_modify') else '无'}")
        lines.append(f"**关键符号**: {', '.join(task.get('key_symbols', [])) if task.get('key_symbols') else '无'}")
        lines.append(f"**验收标准**: {task.get('acceptance', 'N/A')}")
        lines.append("")
    return "\n".join(lines)


def fmt_scan_md(data: dict) -> str:
    lines = ["# 静态扫描报告\n", data.get("summary", ""), ""]
    for issue in data.get("issues", []):
        lines.append(
            f"- [{issue.get('severity', '').upper()}] "
            f"`{issue.get('file', '')}:{issue.get('line', '')}` — "
            f"{issue.get('rule', '')}: {issue.get('message', '')}"
        )
    if not data.get("issues"):
        lines.append("未发现问题。")
    return "\n".join(lines)


def fmt_review_md(data: dict) -> str:
    lines = [f"# 代码评审报告\n\n总评分: {data.get('overall_score', 'N/A')}\n"]
    for review in data.get("reviews", []):
        lines.append(f"## {review.get('dimension', '')} ({review.get('level', '')})")
        lines.append(review.get("comment", ""))
        lines.append("")
    must_fix = data.get("must_fix", [])
    if must_fix:
        lines.append("## 必须修复\n")
        for item in must_fix:
            lines.append(f"- `{item.get('file', '')}`: {item.get('reason', '')}")
    return "\n".join(lines)


def split_doc_sections(doc_output: dict) -> tuple[str, str, str]:
    """Split LLM output into README, API, and ADVANCED content."""
    sections = doc_output.get("sections", [])
    readme = ""
    api_doc = ""
    advanced = ""
    for section in sections:
        title = section.get("title", section.get("heading", ""))
        content = section.get("content", section.get("body", ""))
        if not content:
            continue
        if "README" in title.upper() or "readme" in title.lower():
            readme = content
        elif "API" in title.upper() or "api" in title.lower() or "接口" in title:
            api_doc = content
        elif "ADVANCED" in title.upper() or "advanced" in title.lower() or "高级" in title or "架构" in title:
            advanced = content
    if not readme and not api_doc and not advanced:
        if len(sections) >= 1:
            readme = sections[0].get("content", sections[0].get("body", ""))
        if len(sections) >= 2:
            api_doc = sections[1].get("content", sections[1].get("body", ""))
        if len(sections) >= 3:
            advanced = sections[2].get("content", sections[2].get("body", ""))
    return readme, api_doc, advanced


def fmt_doc_md(data: dict) -> str:
    lines = ["# 技术文档\n"]
    sections = data.get("sections", [data]) if not isinstance(data, dict) else data.get("sections")
    if sections:
        for section in sections:
            lines.append(f"## {section.get('title', section.get('heading', ''))}")
            lines.append(section.get("content", section.get("body", "")))
            lines.append("")
    else:
        for key, value in data.items():
            if key in ("confidence", "sections"):
                continue
            lines.append(f"## {key}")
            lines.append(str(value)[:2000])
            lines.append("")
    return "\n".join(lines)


def fmt_overview_readme(state, version: int = 1, quality_report: str = "") -> str:
    lines = [
        f"# {state.task_id} v{version} — 交付物总览",
        "",
        f"**原始需求**: {state.requirement}",
        f"**流水线状态**: {'通过' if state.completed else '中断/异常'}",
        f"**修复次数**: {state.fix_count}",
        f"**交付版本**: v{version}",
        "",
        "## 产出物清单",
        "",
        "| 阶段 | 产出 |",
        "|------|------|",
    ]
    if state.planning_output:
        lines.append("| 📋 规划 | docs/01_planning.md |")
    if state.code_dev_output:
        lines.append("| 💻 代码 | code/*.py |")
    if state.unit_test_output:
        lines.append("| 🧪 测试 | tests/*.py |")
    if state.static_scan_output:
        lines.append("| 🔍 扫描 | reports/scan_report.md |")
    if state.code_review_output:
        lines.append("| 👀 评审 | reports/review_report.md |")
    if state.doc_gen_output:
        lines.append("| 📝 文档 | README.md, docs/API.md, docs/ADVANCED.md |")
    if state.arbitration_report:
        lines.append("| ⚖️ 仲裁 | reports/arbitration.json |")
    lines.append("| 📦 依赖 | requirements.txt |")
    lines.append("| 🔧 工具 | Makefile, Dockerfile |")
    lines.extend(["", "## 目录结构", "```", f"{state.task_id}/v{version}/"])
    lines.extend(["├── README.md", "├── OVERVIEW.md", "├── CHANGELOG.md", "├── requirements.txt"])
    lines.extend(["├── Makefile", "├── Dockerfile", "├── code/"])
    if state.code_dev_output:
        for file_info in state.code_dev_output.get("files", []):
            lines.append(f"│   ├── {file_info.get('path', 'untitled.py')}")
    lines.append("├── tests/")
    if state.unit_test_output:
        for test in state.unit_test_output.get("tests", []):
            lines.append(f"│   ├── {test.get('path', 'test_untitled.py')}")
        lines.append("│   ├── coverage_report.txt")
    lines.extend(["├── docs/", "│   ├── API.md", "│   ├── ADVANCED.md", "└── reports/"])
    if state.planning_output:
        lines.insert(lines.index("│   ├── API.md"), "│   ├── 01_planning.md")
    if state.static_scan_output:
        lines.append("    ├── scan_report.md")
    if state.code_review_output:
        lines.append("    ├── review_report.md")
    lines.extend(["    ├── arbitration.json", "    ├── quality_report.md", "```"])
    if quality_report:
        lines.append(f"\n{quality_report}")
    return "\n".join(lines)

