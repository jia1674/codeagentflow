"""Shared chart helpers — deduplicated Plotly rendering."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from frontend.assets.design import (
    C_DANGER,
    C_GRAY,
    C_PRIMARY,
    C_PRIMARY_LIGHT,
    C_SUCCESS,
    C_WARNING,
)


def role_short(role: str) -> str:
    """Human-readable short label for an agent role."""
    return role.replace("_agent", "").replace("_", " ").title()


def timing_bar(timings: dict, *, compact: bool = False):
    """Bar chart: per-node wall-clock time.

    Args:
        timings: Dict of node_name → seconds.
        compact: If True, render a shorter chart with less padding (monitor page).
    """
    from frontend.assets.design import PARALLEL_NODES, PIPELINE_NODES

    if compact:
        t_items = []
        for k, v in timings.items():
            label = f"{k}\n(并行)" if k in ("static_scan", "code_review") else k
            t_items.append({"节点": label, "耗时 (s)": v})
        if not t_items:
            return None
        df = pd.DataFrame(t_items)
    else:
        node_order = [n for n, _, _ in PIPELINE_NODES]
        ordered = []
        for n in node_order:
            if n == "parallel":
                for sub in PARALLEL_NODES:
                    if sub in timings:
                        ordered.append((f"{sub}\n(并行)", timings[sub]))
            elif n in timings:
                ordered.append((n, timings[n]))
        if not ordered:
            return None
        df = pd.DataFrame(ordered, columns=["节点", "耗时 (s)"])

    fig = px.bar(
        df, x="节点", y="耗时 (s)",
        color="耗时 (s)", color_continuous_scale=["#818cf8", C_PRIMARY, "#3730a3"],
    )
    fig.update_layout(
        height=280 if compact else 300,
        margin=dict(l=0, r=0, t=10 if compact else 30, b=0),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font_family="Inter",
    )
    fig.update_xaxes(tickangle=-30)
    return fig


# Backward-compatible alias
def timing_bar_small(timings: dict):
    """Compact timing bar chart for monitor page (deprecated alias)."""
    import warnings
    warnings.warn("timing_bar_small is deprecated, use timing_bar(timings, compact=True)", DeprecationWarning, stacklevel=2)
    return timing_bar(timings, compact=True)


def confidence_bars(confs: dict):
    """Bar chart: per-agent confidence scores with 0.7 reference line."""
    roles = [role_short(r) for r in confs]
    vals = list(confs.values())
    colors = [
        C_SUCCESS if v >= 0.7 else C_WARNING if v >= 0.5 else C_DANGER
        for v in vals
    ]
    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=roles, y=vals, marker_color=colors,
        text=[f"{v:.2f}" for v in vals], textposition="outside",
        textfont_size=13,
    ))
    fig.update_layout(
        yaxis_range=[0, 1.05], yaxis_title="置信度",
        height=280, margin=dict(l=0, r=0, t=10, b=40),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font_family="Inter",
    )
    fig.add_hline(y=0.7, line_dash="dash", line_color=C_GRAY, opacity=0.5)
    return fig


def trust_ring(rate: float, *, size: int = 130, color: str = ""):
    """Donut ring chart for a single agent trust score.

    Extracted from ``trust_dashboard.py`` ring-card rendering loop.

    Args:
        rate: Success/trust rate (0.0–1.0).
        size: Width and height in pixels (default 130).
        color: Ring fill color. Falls back to green/yellow/red thresholds.

    Returns:
        A Plotly ``go.Figure`` ready for ``st.plotly_chart()``.
    """
    if not color:
        if rate >= 0.80:
            color = C_SUCCESS
        elif rate >= 0.60:
            color = C_WARNING
        else:
            color = C_DANGER

    fig = go.Figure(go.Pie(
        values=[rate, max(1 - rate, 0.001)],
        hole=0.7,
        marker_colors=[color, "rgba(229,231,235,0.25)"],
        textinfo="none",
        showlegend=False,
        hoverinfo="skip",
        sort=False,
    ))
    fig.update_layout(
        width=size, height=size,
        margin=dict(l=5, r=5, t=5, b=5),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    fig.add_annotation(
        text=f"{rate:.2f}",
        font=dict(size=max(14, size // 6), color=color, family="Inter"),
        showarrow=False, x=0.5, y=0.5,
    )
    return fig
