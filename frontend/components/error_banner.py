"""Error banner component."""

from __future__ import annotations

import html

import streamlit as st

from frontend.assets.design import C_DANGER, C_GRAY, C_WARNING, ERROR_LABELS, STAGE_LABELS


def render(error_info: dict | None):
    """Render a structured error card with code, message, stage, and hint."""
    if not error_info or not isinstance(error_info, dict):
        return

    code = error_info.get("code", "AGENT_ERROR")
    icon, label = ERROR_LABELS.get(code, ("⚠️", "未知错误"))
    message = error_info.get("message", "")
    stage = error_info.get("stage", "")
    hint = error_info.get("hint", "")
    stage_label = STAGE_LABELS.get(stage, stage) if stage else ""

    st.markdown(f"""
    <div class="error-banner">
        <div style="display:flex; align-items:center; gap:8px;">
            <span style="font-size:22px;">{icon}</span>
            <span style="font-weight:700; font-size:16px; color:{C_DANGER};">{html.escape(label)}</span>
            <span class="error-code">{html.escape(code)}</span>
        </div>
        <div class="error-message">{html.escape(message[:500])}</div>
        {f'<div class="error-hint">💡 {html.escape(hint)}</div>' if hint else ''}
        {f'<div class="error-meta"><span class="error-stage">{html.escape(stage_label)}</span><span>此阶段发生异常</span></div>' if stage_label else ''}
    </div>
    """, unsafe_allow_html=True)
