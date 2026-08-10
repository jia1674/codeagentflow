"""Delivery preview component."""

from __future__ import annotations

import html

import streamlit as st

from frontend.assets.design import C_DANGER, C_GRAY, C_SUCCESS, C_WARNING


def render(state: dict):
    """Render delivery package preview: quality score, file counts, issues."""
    manifest = state.get("package_manifest") or {}
    self_check = state.get("delivery_self_check") or {}
    verification = state.get("package_verification") or {}
    if not manifest and not self_check and not verification:
        return

    st.markdown('<div class="section-title">📦 交付预览</div>', unsafe_allow_html=True)
    p1, p2, p3, p4 = st.columns(4)
    quality = manifest.get("quality_score", state.get("quality_score", 0))
    file_count = len(manifest.get("files", []))
    with p1:
        st.markdown(f'<div class="metric-card"><div class="value">{quality}</div><div class="label">质量分</div></div>', unsafe_allow_html=True)
    with p2:
        st.markdown(f'<div class="metric-card"><div class="value">{file_count}</div><div class="label">交付文件</div></div>', unsafe_allow_html=True)
    with p3:
        status = self_check.get("status", "unknown")
        color = C_SUCCESS if status == "passed" else C_WARNING if status == "warning" else C_DANGER
        st.markdown(f'<div class="metric-card"><div class="value" style="-webkit-text-fill-color:{color};">{html.escape(str(status))}</div><div class="label">交付前自检</div></div>', unsafe_allow_html=True)
    with p4:
        status = verification.get("status", "unknown")
        color = C_SUCCESS if status == "passed" else C_WARNING if status == "warning" else C_DANGER
        st.markdown(f'<div class="metric-card"><div class="value" style="-webkit-text-fill-color:{color};">{html.escape(str(status))}</div><div class="label">ZIP 后验证</div></div>', unsafe_allow_html=True)

    counts = manifest.get("file_counts", {})
    deps = manifest.get("dependencies", [])
    tests = manifest.get("tests", [])
    st.markdown(
        f'<div class="card" style="margin:12px 0;">'
        f'<b>交付清单</b>'
        f'<div style="margin-top:8px;color:{C_GRAY};font-size:13px;">'
        f'代码文件 {counts.get("code", 0)} · 测试文件 {counts.get("tests", 0)} · 文档 {counts.get("docs", 0)} · 报告 {counts.get("reports", 0)} · '
        f'依赖 {len(deps)} · pytest 文件 {len(tests)}'
        f'</div></div>',
        unsafe_allow_html=True,
    )
    issues = (self_check.get("issues", []) or []) + (verification.get("issues", []) or [])
    if issues:
        with st.expander(f"交付问题摘要（{len(issues)}）", expanded=False):
            for issue in issues[:20]:
                st.markdown(f"- {issue}")
    if manifest.get("files"):
        with st.expander("交付文件树", expanded=False):
            st.code("\n".join(manifest.get("files", [])[:300]), language="text")
