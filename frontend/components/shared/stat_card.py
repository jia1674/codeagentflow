"""Unified stat/metric card component — replaces .metric-card and .stat-card HTML."""

from __future__ import annotations

import html

import streamlit as st

from frontend.assets.design import C_PRIMARY


def render(
    value,
    label: str,
    *,
    color: str = "",
    value_size: str = "28px",
    columns=None,   # optional: st.columns() context for single-card mode
):
    """Render a single KPI stat card.

    Args:
        value: Display value (number, string, or "-").
        label: Label text below the value.
        color: Optional CSS color for the value text (defaults to primary).
        value_size: Font size override for the value.
        columns: If provided, renders inside this column context (e.g. ``with col: render(...)``).
    """
    ctx = columns or st
    vcolor = color or C_PRIMARY
    with ctx:
        st.markdown(
            f'<div class="stat-card">'
            f'<div class="stat-value" style="font-size:{value_size};color:{vcolor};">{html.escape(str(value))}</div>'
            f'<div class="stat-label">{html.escape(label)}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )


def render_row(items: list[tuple], *, cols: int = 4):
    """Render a row of stat cards.

    Args:
        items: List of ``(value, label)`` tuples.
        cols: Number of columns (default 4). Auto-clamped if fewer items.
    """
    if not items:
        return
    n = min(cols, len(items))
    columns = st.columns(n)
    for i, (value, label) in enumerate(items):
        render(value, label, columns=columns[i])
