"""Unified page hero banner — eliminates duplicated hero HTML across all pages."""

from __future__ import annotations

import html

import streamlit as st


def render(title: str, subtitle: str = "", icon: str = ""):
    """Render a gradient page-hero banner.

    Args:
        title: Page title text (e.g. "创建研发任务").
        subtitle: Optional description below the title.
        icon: Optional emoji icon prepended to the title.
    """
    title_text = f"{icon} {html.escape(title)}" if icon else html.escape(title)
    subtitle_html = f"<p>{html.escape(subtitle)}</p>" if subtitle else ""
    st.markdown(f"""
    <div class="page-hero">
        <h1>{title_text}</h1>
        {subtitle_html}
    </div>
    """, unsafe_allow_html=True)
