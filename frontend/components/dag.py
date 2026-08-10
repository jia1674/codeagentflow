"""Pipeline DAG visualization component."""

from __future__ import annotations

import streamlit as st

from frontend.assets.design import (
    C_SUCCESS,
    C_WARNING,
    PARALLEL_NODES,
    PIPELINE_NODES,
    STAGE_LABELS,
)


def _parallel_started(stage: str) -> bool:
    """Check if either parallel node has started/completed."""
    return any(stage.startswith(n) for n in PARALLEL_NODES)


def _stage_started(node: str, stage: str) -> bool:
    if not stage:
        return False
    if node == "correction" and stage.startswith("correction"):
        return True
    if node == "parallel":
        return _parallel_started(stage)
    return stage.startswith(node)


def render(current_stage: str, node_timings: dict, hitl_active: bool):
    """Render 7-node pipeline DAG with parallel fork/merge visualization."""
    n = len(PIPELINE_NODES)
    cols = st.columns([1, 0.15, 1, 0.15, 1, 0.15, 1, 0.15, 1, 0.15, 1, 0.15, 1])
    col_idx = 0

    for i, (node, icon, label) in enumerate(PIPELINE_NODES):
        # ── Determine card CSS ──
        if node == "parallel":
            scan_done = "static_scan" in node_timings
            review_done = "code_review" in node_timings
            if scan_done and review_done:
                css_class = "dag-done"
            elif hitl_active and not scan_done and not review_done:
                css_class = "dag-hitl"
            elif _parallel_started(current_stage):
                css_class = "dag-active"
            else:
                css_class = "dag-pending"
        else:
            if node in node_timings:
                css_class = "dag-done"
            elif hitl_active and node == "correction":
                css_class = "dag-hitl"
            elif _stage_started(node, current_stage):
                css_class = "dag-active"
            else:
                css_class = "dag-pending"

        # ── Card ──
        with cols[col_idx]:
            if node == "parallel":
                scan_time = node_timings.get("static_scan")
                review_time = node_timings.get("code_review")
                scan_t = f'<span class="time">{scan_time:.1f}s</span>' if isinstance(scan_time, (int, float)) else ""
                review_t = f'<span class="time">{review_time:.1f}s</span>' if isinstance(review_time, (int, float)) else ""
                status = css_class.replace("dag-", "")
                st.markdown(
                    f'<div class="dag-stage dag-parallel {css_class}" role="status" aria-label="并行阶段: 扫描与评审 - {status}">'
                    f'<div class="parallel-row"><span class="icon" aria-hidden="true">🔍</span><span class="label">扫描</span>{scan_t}</div>'
                    f'<div class="parallel-row"><span class="icon" aria-hidden="true">👀</span><span class="label">评审</span>{review_t}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            else:
                timing = node_timings.get(node)
                time_html = f'<span class="time">{timing:.1f}s</span>' if isinstance(timing, (int, float)) else ""
                status = css_class.replace("dag-", "")
                st.markdown(
                    f'<div class="dag-stage {css_class}" role="status" aria-label="{label}: {status}">'
                    f'<span class="icon" aria-hidden="true">{icon}</span>'
                    f'<span class="label">{label}</span>'
                    f'{time_html}'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        col_idx += 1

        # ── Connector ──
        if i < n - 1:
            with cols[col_idx]:
                next_node = PIPELINE_NODES[i + 1][0]
                if node == "unit_test" and next_node == "parallel":
                    conn_icon = "⇉"
                elif node == "parallel":
                    conn_icon = "⇇"
                else:
                    conn_icon = "→"

                if node == "parallel":
                    conn_active = _parallel_started(current_stage) or (
                        "static_scan" in node_timings and "code_review" in node_timings
                    )
                elif node in node_timings:
                    conn_active = True
                elif _stage_started(node, current_stage):
                    conn_active = True
                else:
                    conn_active = False
                conn_class = "done" if conn_active else ""

                st.markdown(
                    f'<div class="dag-connector {conn_class}">{conn_icon}</div>',
                    unsafe_allow_html=True,
                )
            col_idx += 1
