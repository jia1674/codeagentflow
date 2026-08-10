from __future__ import annotations

from app.core.config import get_settings
from app.delivery.formatters import split_doc_sections
from app.delivery.self_check import fmt_delivery_self_check_md


def quality_gate(
    doc_output: dict,
    imports_list: list[str],
    ast_routes: list[dict],
    state,
    delivery_self_check: dict | None = None,
) -> tuple[str, int]:
    """Score delivery quality across dimensions and return (markdown_report, score).

    All scoring thresholds are sourced from ``DeliverySettings`` (configurable via
    env vars / .env).  See ``app/core/config.py`` for the full list.
    """
    s = get_settings().delivery
    readme, api, advanced = split_doc_sections(doc_output)
    scores = {}

    doc_score = 100
    if not readme:
        doc_score -= s.doc_missing_readme_penalty
    if not api:
        doc_score -= s.doc_missing_api_penalty
    if not advanced:
        doc_score -= s.doc_missing_advanced_penalty
    if len(readme) < s.doc_min_readme_chars:
        doc_score -= s.doc_short_content_penalty
    if len(api) < s.doc_min_api_chars:
        doc_score -= s.doc_short_content_penalty
    if len(advanced) < s.doc_min_advanced_chars:
        doc_score -= s.doc_short_content_penalty
    scores["文档完整性"] = max(0, doc_score)

    api_score = 100
    if ast_routes:
        covered = sum(1 for route in ast_routes if route["path"] in api)
        api_score = max(0, int(covered / len(ast_routes) * 100)) if ast_routes else 100
    scores["API覆盖度"] = api_score

    dep_score = 100
    if imports_list and not doc_output.get("dependencies"):
        dep_score = 100 - s.dep_missing_penalty
    scores["依赖精度"] = dep_score

    code_score = 100
    if not state.code_dev_output:
        code_score -= s.code_no_dev_penalty
    if not state.unit_test_output:
        code_score -= s.code_no_test_penalty
    if not state.static_scan_output:
        code_score -= s.code_no_scan_penalty
    scores["产出物完整度"] = max(0, code_score)

    sec_score = 100
    scan = state.static_scan_output or {}
    high_count = scan.get("high_severity_count", 0)
    issues = scan.get("issues", [])
    if high_count > 0:
        sec_score = max(0, 100 - high_count * s.sec_per_high_penalty)
    elif issues:
        sec_score = max(0, 100 - len(issues) * s.sec_per_issue_penalty)
    scores["安全态势"] = sec_score

    self_check = delivery_self_check or {}
    self_check_status = self_check.get("status", "skipped")
    if self_check_status == "passed":
        self_check_score = s.self_check_passed_score
    elif self_check_status == "warning":
        self_check_score = s.self_check_warning_score
    elif self_check_status == "failed":
        self_check_score = s.self_check_failed_score
    else:
        self_check_score = s.self_check_skipped_score
    scores["交付自检"] = self_check_score

    overall = sum(scores.values()) // len(scores)

    if overall >= s.overall_excellent_threshold:
        rating = '🏆 优秀'
    elif overall >= s.overall_good_threshold:
        rating = '👍 良好'
    elif overall >= s.overall_warn_threshold:
        rating = '⚠️ 一般'
    else:
        rating = '🔴 需改进'

    lines = [
        "# 交付物质量评分",
        "",
        f"**综合评分**: {overall}/100",
        f"**评级**: {rating}",
        "",
        "| 维度 | 评分 | 说明 |",
        "|------|------|------|",
    ]
    dim_notes = {
        "文档完整性": f"{'✅' if doc_score >= 70 else '⚠️'} README {'已' if readme else '未'}生成, API {'已' if api else '未'}生成",
        "API覆盖度": f"{'✅' if api_score >= 70 else '⚠️'} AST 提取 {len(ast_routes)} 个端点, 文档覆盖 {api_score}%",
        "依赖精度": f"{'✅' if dep_score >= 70 else '⚠️'} 提取 {len(imports_list)} 个第三方库",
        "产出物完整度": f"{'✅' if code_score >= 70 else '⚠️'} 代码/测试/扫描/文档",
        "安全态势": f"{'✅' if sec_score >= 70 else '⚠️'} 高危: {high_count}, 总问题: {len(issues)}",
        "交付自检": f"{'✅' if self_check_score >= 85 else '⚠️'} 状态: {self_check_status}, 问题: {len(self_check.get('issues', []))}",
    }
    for dim, score in scores.items():
        lines.append(f"| {dim} | {score}/100 | {dim_notes.get(dim, '')} |")
    if delivery_self_check:
        lines.extend(["", "## 交付前自检摘要", ""])
        lines.append(fmt_delivery_self_check_md(delivery_self_check, compact=True))
    return "\n".join(lines), overall

