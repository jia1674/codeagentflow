"""Delivery view page — all agent outputs (plan, code, tests, scan, review, docs, arbitration)."""

from __future__ import annotations

import html

import pandas as pd
import streamlit as st

from frontend.assets.design import (
    C_DANGER,
    C_GRAY,
    C_INFO,
    C_PRIMARY,
    C_SUCCESS,
    C_WARNING,
)
from frontend.components import charts, delivery, error_banner
from frontend.components.shared.empty_state import render as empty_state
from frontend.components.shared.page_hero import render as page_hero
from frontend.components.shared.status_banner import TaskStatus, render as status_banner
from frontend.components.shared.task_lookup import render as task_lookup
from frontend.utils.api import api_call, download_package_bytes


OUTPUT_KEYS = [
    "planning", "code_dev", "unit_test",
    "static_scan", "code_review", "doc_gen",
]


def render():
    page_hero("交付物查看", "查看 Agent 流水线产出的代码、测试、扫描报告、评审意见、文档与仲裁记录", "📦")

    submitted, result_tid = task_lookup(button_label="🔍 加载交付物", key_prefix="delivery")

    if result_tid:
        # Prefer session-state cache for the *current* task; fall back to API
        run = st.session_state.get("run_result") or {}
        if not isinstance(run, dict) or st.session_state.get("current_task_id") != result_tid:
            run = {}

        with st.spinner("🔄 正在加载交付物..."):
            sc, state = api_call("GET", f"/api/agent/state/{result_tid}")
        if sc != 200 or not state:
            empty_state("📭", "未找到交付物",
                        f"任务 <code>{html.escape(result_tid)}</code> 不存在或尚未执行")
        else:
            outputs = {}
            for key in OUTPUT_KEYS:
                # Session state may have fresher output than the state snapshot
                outputs[key] = run.get(f"{key}_output") or state.get(f"{key}_output")
            test_results = run.get("test_results") or state.get("test_results")

            if state.get("error"):
                status_banner(TaskStatus.ERROR, task_id=result_tid)
                error_banner.render(state.get("error_info"))
            elif state.get("completed"):
                status_banner(TaskStatus.COMPLETED, task_id=result_tid)
                version = state.get("package_version", 1)
                zip_bytes = download_package_bytes(result_tid, version)
                if zip_bytes is not None:
                    st.download_button(
                        label=f"📥 下载交付物 v{version} (ZIP)",
                        data=zip_bytes, file_name=f"{result_tid}_v{version}.zip",
                        mime="application/zip", use_container_width=True,
                    )
                else:
                    st.warning("⚠️ 无法获取交付物文件，可能已被清理或后端不可达")
            elif state.get("correction_active"):
                status_banner(TaskStatus.HITL, task_id=result_tid)
            else:
                status_banner(TaskStatus.RUNNING, task_id=result_tid)

            delivery.render(state)

            # Lazy tab loading — real st.tabs()
            TAB_LABELS = ["📋 规划", "💻 代码", "🧪 测试", "🔍 扫描", "👀 评审", "📝 文档", "⚖️ 仲裁"]
            tabs = st.tabs(TAB_LABELS)
            with tabs[0]:
                _render_planning(outputs.get("planning"))
            with tabs[1]:
                _render_code(outputs.get("code_dev"))
            with tabs[2]:
                _render_tests(outputs.get("unit_test"), test_results)
            with tabs[3]:
                _render_scan(outputs.get("static_scan"))
            with tabs[4]:
                _render_review(outputs.get("code_review"))
            with tabs[5]:
                _render_docs(outputs.get("doc_gen"))
            with tabs[6]:
                _render_arbitration(state.get("arbitration_report"))

            # Trust snapshot (guard against non-dict snapshots from corrupt state)
            arb_report = state.get("arbitration_report") or {}
            trust_snap = arb_report.get("agent_trust_snapshot")
            if isinstance(trust_snap, dict) and trust_snap:
                st.markdown('<div class="section-title">🛡️ 仲裁时 Agent 信任快照</div>', unsafe_allow_html=True)
                df_trust = pd.DataFrame([
                    {"Agent": charts.role_short(r),
                     "成功率": f"{d.get('recent_success_rate', 0):.2f}",
                     "衰减因子": d.get("decay_factor", 1.0)}
                    for r, d in trust_snap.items()
                ])
                st.dataframe(df_trust, use_container_width=True, hide_index=True)
    else:
        empty_state("📦", "查看流水线产出",
                    "输入已完成任务 ID，查看全部 Agent 的完整交付物（含测试执行结果）")


# ── Shared HTML helpers ──

def _border_card(content_html: str, border_color: str) -> str:
    """Render a ``<div class="card">`` with a coloured left border."""
    return (
        f'<div class="card" style="margin:6px 0; border-left:4px solid {border_color}; padding:10px 14px;">'
        f'{content_html}</div>'
    )


def _kv_row(label: str, value: str, value_color: str = "", label_color: str = "") -> str:
    """Render a horizontal label–value pair (coverage %, review score, etc.)."""
    lc = f'color:{label_color};' if label_color else ""
    vc = f'color:{value_color};' if value_color else ""
    return (
        f'<div class="stat-card" style="margin-bottom:16px; text-align:left; display:flex; align-items:center; gap:16px;">'
        f'<span style="font-size:14px; {lc}">{html.escape(label)}</span>'
        f'<span style="font-size:32px; font-weight:700; {vc}">{html.escape(str(value))}</span>'
        f'</div>'
    )


# ── Sub-renderers ──

def _render_planning(plan):
    if not plan:
        empty_state("📋", "尚无规划产出",
                    "规划阶段尚未完成或未执行。请确认任务在「任务创建」页面已成功提交。",
                    animate=True)
        return
    if isinstance(plan, dict):
        sub_tasks = plan.get("sub_tasks", [])
        if sub_tasks:
            for idx, task in enumerate(sub_tasks, 1):
                phase = task.get("phase", "?")
                desc = task.get("description", "")
                acc = task.get("acceptance", "")
                body = (
                    f'<b>#{idx} {html.escape(str(phase))}</b>'
                    f'<div style="margin-top:4px; color:{C_GRAY};">{html.escape(desc)}</div>'
                    f'<div style="margin-top:2px; font-size:13px; color:{C_SUCCESS};">✓ {html.escape(acc)}</div>'
                )
                st.markdown(_border_card(body, C_PRIMARY), unsafe_allow_html=True)
        else:
            with st.expander("📄 原始规划数据", expanded=False):
                st.json(plan)
    else:
        st.markdown(str(plan))


def _render_code(code):
    if not code:
        empty_state("💻", "尚无代码产出",
                    "编码阶段尚未完成。请确认任务正在运行或已完成规划阶段。",
                    animate=True)
        return
    if isinstance(code, dict):
        files = code.get("files", [])
        summary = code.get("summary", "")
        if summary:
            st.markdown(f'<div class="subtle" style="margin-bottom:12px;">{html.escape(summary)}</div>', unsafe_allow_html=True)
        if files:
            for f in files:
                path = f.get("path", "untitled.py")
                content = f.get("content", "")
                lang = f.get("language", "python")
                st.markdown(f'**📄 {path}**')
                st.code(content, language=lang or "python")
        else:
            with st.expander("📄 原始代码数据", expanded=False):
                st.json(code)
    else:
        st.code(str(code), language="python")


def _render_tests(tests, test_results):
    if not tests:
        empty_state("🧪", "尚无测试产出",
                    "单元测试阶段尚未完成。请确认任务正在运行或已完成编码阶段。",
                    animate=True)
        return
    if isinstance(tests, dict):
        cov = tests.get("coverage_estimate")
        if cov is not None:
            cov_color = C_SUCCESS if cov >= 0.7 else C_WARNING if cov >= 0.4 else C_DANGER
            st.markdown(_kv_row("预估覆盖率", f"{cov:.0%}", value_color=cov_color, label_color=C_GRAY), unsafe_allow_html=True)
        if test_results and isinstance(test_results, dict):
            tr = test_results
            if tr.get("skipped"):
                st.caption(f"⏭️ {tr.get('reason', 'pytest 未安装，测试未实际运行')}")
            elif tr.get("mock"):
                st.caption("🔶 Mock 模式 — 测试模拟全部通过")
                # F11: still show generated test code even in mock mode
                if isinstance(tests, dict):
                    mock_tests = tests.get("tests", tests.get("test_cases", []))
                elif isinstance(tests, list):
                    mock_tests = tests
                else:
                    mock_tests = []
                if mock_tests:
                    with st.expander("📋 查看生成的测试代码", expanded=False):
                        for tc in mock_tests:
                            if isinstance(tc, dict):
                                path = tc.get("path", tc.get("file", "test_unknown.py"))
                                content = tc.get("content", tc.get("code", str(tc)))
                                lang = tc.get("language", "python")
                                st.markdown(f'**📄 {html.escape(str(path))}**')
                                st.code(str(content), language=lang)
                            else:
                                st.code(str(tc), language="python")
            else:
                passed = tr.get("passed", 0)
                failed = tr.get("failed", 0)
                errors = tr.get("errors", 0)
                total = tr.get("total", 0)
                all_pass = tr.get("all_passed", False)
                status_icon = "✅" if all_pass else "❌"
                status_color = C_SUCCESS if all_pass else C_DANGER
                st.markdown(
                    f'<div class="stat-card" style="margin-bottom:16px; text-align:left;">'
                    f'<div style="display:flex; align-items:center; gap:8px; margin-bottom:8px;">'
                    f'<span style="font-size:20px;">{status_icon}</span>'
                    f'<span style="font-weight:700; font-size:16px; color:{status_color};">测试执行结果</span></div>'
                    f'<div style="display:flex; gap:20px;">'
                    f'<div><span style="font-size:24px; font-weight:700; color:{C_SUCCESS};">{passed}</span><span style="color:{C_GRAY}; font-size:13px;"> 通过</span></div>'
                    f'<div><span style="font-size:24px; font-weight:700; color:{C_DANGER};">{failed}</span><span style="color:{C_GRAY}; font-size:13px;"> 失败</span></div>'
                    f'<div><span style="font-size:24px; font-weight:700; color:{C_WARNING};">{errors}</span><span style="color:{C_GRAY}; font-size:13px;"> 错误</span></div>'
                    f'<div><span style="font-size:24px; font-weight:700; color:{C_GRAY};">{total}</span><span style="color:{C_GRAY}; font-size:13px;"> 总计</span></div>'
                    f'</div></div>',
                    unsafe_allow_html=True,
                )
                failures = tr.get("failures", [])
                if failures:
                    st.markdown("**失败详情**")
                    for i, fb in enumerate(failures, 1):
                        with st.expander(f"失败 #{i}", expanded=i <= 2):
                            st.code(fb[:800], language="text")
        test_code = tests.get("test_code") or tests.get("tests") or tests
        if isinstance(test_code, str):
            st.code(test_code, language="python")
        elif isinstance(test_code, list):
            for t in test_code:
                st.code(str(t), language="python")
        else:
            with st.expander("📄 原始测试数据", expanded=False):
                st.json(tests)
    else:
        st.code(str(tests), language="python")


def _render_scan(scan):
    if not scan:
        empty_state("🔍", "尚无扫描产出",
                    "静态扫描阶段尚未完成。请确认任务正在运行或已完成测试阶段。",
                    animate=True)
        return
    if isinstance(scan, dict):
        issues = scan.get("issues", [])
        if not isinstance(issues, list):
            issues = []
        high_count = scan.get("high_severity_count") or 0
        if not isinstance(high_count, (int, float)):
            high_count = 0
        scan_color = C_SUCCESS if high_count == 0 else C_DANGER
        st.markdown(
            f'<div style="display:flex; gap:16px; margin-bottom:16px;">'
            f'<div class="stat-card"><div class="stat-value" style="color:{scan_color};">{high_count}</div><div class="stat-label">高危问题</div></div></div>',
            unsafe_allow_html=True,
        )
        summary = scan.get("summary", "")
        if summary:
            st.markdown(f'<div class="subtle" style="margin-bottom:12px;">{summary}</div>', unsafe_allow_html=True)
        if issues:
            st.markdown("**问题清单**")
            st.dataframe(pd.DataFrame(issues), use_container_width=True)
        else:
            st.markdown('<div class="status-banner status-success" style="margin:8px 0;">✅ 未发现代码质量问题</div>', unsafe_allow_html=True)
    else:
        st.markdown(str(scan))


def _render_review(review):
    if not review:
        empty_state("👀", "尚无评审产出",
                    "代码评审阶段尚未完成。请确认任务正在运行或已完成并行审查阶段。",
                    animate=True)
        return
    if isinstance(review, dict):
        score = review.get("overall_score", "-")
        score_color = C_SUCCESS if isinstance(score, (int, float)) and score >= 7 else C_WARNING
        st.markdown(_kv_row("综合评分", str(score), value_color=score_color, label_color=C_GRAY) + f'<span style="color:{C_GRAY};">/ 10</span>', unsafe_allow_html=True)
        must_fix = review.get("must_fix", [])
        if must_fix:
            st.markdown("**🔴 必须修复**")
            for item in must_fix:
                st.markdown(_border_card(html.escape(str(item)), C_DANGER), unsafe_allow_html=True)
        suggestions = review.get("suggestions", [])
        if suggestions:
            st.markdown("**💡 改进建议**")
            for item in suggestions:
                st.markdown(_border_card(html.escape(str(item)), C_INFO), unsafe_allow_html=True)
        if not must_fix and not suggestions:
            with st.expander("📄 原始评审数据", expanded=False):
                st.json(review)
    else:
        st.markdown(str(review))


def _render_docs(doc):
    if not doc:
        empty_state("📝", "尚无文档产出",
                    "文档生成阶段尚未完成。请确认任务已通过仲裁并成功生成交付物。",
                    animate=True)
        return
    if isinstance(doc, dict):
        sections = doc.get("sections", [])
        if sections:
            doc_tabs_labels = []
            doc_tabs_content = []
            for s in sections:
                title = s.get("title", s.get("heading", "文档"))
                content = s.get("content", s.get("body", ""))
                icon = "📘"
                if "README" in title.upper():
                    icon = "📘"
                elif "API" in title.upper() or "接口" in title:
                    icon = "🔌"
                elif "ADVANCED" in title.upper() or "高级" in title or "架构" in title:
                    icon = "🏗️"
                doc_tabs_labels.append(f"{icon} {title}")
                doc_tabs_content.append(content)
            if doc_tabs_labels:
                doc_subtabs = st.tabs(doc_tabs_labels)
                for i, content in enumerate(doc_tabs_content):
                    with doc_subtabs[i]:
                        st.markdown(content)
            else:
                with st.expander("📄 原始文档数据", expanded=False):
                    st.json(doc)
        else:
            with st.expander("📄 原始文档数据", expanded=False):
                st.json(doc)
    else:
        st.markdown(str(doc))


def _render_arbitration(report):
    if not report:
        empty_state("⚖️", "尚无仲裁报告",
                    "仲裁阶段尚未完成。请确认任务已通过代码评审和静态扫描阶段。",
                    animate=True)
        return

    level = report.get("level", "?")
    sev = report.get("total_severity", "?")
    next_action = report.get("next_action", "?")

    st.markdown(
        f'<div style="display:flex; gap:12px; margin-bottom:16px;">'
        f'<div class="stat-card"><div class="stat-value" style="font-size:20px; text-transform:uppercase;">{html.escape(str(level))}</div><div class="stat-label">判定级别</div></div>'
        f'<div class="stat-card"><div class="stat-value">{html.escape(str(sev))}</div><div class="stat-label">严重度总分</div></div>'
        f'<div class="stat-card"><div class="stat-value" style="font-size:18px;">{html.escape(str(next_action))}</div><div class="stat-label">路由决策</div></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    conflicts = report.get("conflicts", [])
    if conflicts:
        st.markdown("**冲突明细**")
        for c in conflicts:
            if not isinstance(c, dict):
                st.text(f"⚠️ 无效冲突记录: {str(c)[:200]}")
                continue
            body = (
                f'<b>{html.escape(str(c.get("type", "unknown")))}</b>'
                f'<span class="badge badge-high" style="margin-left:8px;">{html.escape(str(c.get("severity", "?")))}</span>'
                f'<div style="margin-top:4px; color:{C_GRAY};">{html.escape(str(c.get("detail", "")))}</div>'
            )
            st.markdown(_border_card(body, C_DANGER), unsafe_allow_html=True)
    else:
        st.markdown('<div class="status-banner status-success">✅ 无冲突 — 所有阶段通过仲裁审核</div>', unsafe_allow_html=True)

    with st.expander("📄 原始 JSON 数据", expanded=False):
        st.json(report)
