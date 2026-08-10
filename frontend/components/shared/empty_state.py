"""Unified empty state placeholder — eliminates duplicated empty-state HTML."""

from __future__ import annotations

import html

import streamlit as st


def render(icon: str, title: str, detail: str = "", *, animate: bool = True):
    """Render a centered empty-state placeholder.

    Args:
        icon: Large emoji icon (e.g. "📡").
        title: Bold heading text.
        detail: Optional descriptive text below the heading.
        animate: If True, add fade-in animation (default True).
    """
    anim_class = " animate-fade-in" if animate else ""
    detail_html = f"<div>{html.escape(detail)}</div>" if detail else ""
    st.markdown(f"""
    <div class="empty-state{anim_class}">
        <div class="icon">{html.escape(icon)}</div>
        <div style="font-size:16px; font-weight:600; margin-bottom:8px;">{html.escape(title)}</div>
        {detail_html}
    </div>
    """, unsafe_allow_html=True)
