"""Task monitoring page — live state, DAG, timing/confidence charts."""

from __future__ import annotations

import html

import streamlit as st

from frontend.components import charts, dag, error_banner
from frontend.components.shared.empty_state import render as empty_state
from frontend.components.shared.page_hero import render as page_hero
from frontend.components.shared.safe_json import render as safe_json
from frontend.components.shared.stat_card import render as stat_card
from frontend.components.shared.status_banner import TaskStatus, from_state, render as status_banner
from frontend.components.shared.task_lookup import render as task_lookup
from frontend.utils.api import api_call
from frontend.utils.auto_refresh import run as auto_refresh
from frontend.utils.ws import sse_stop


def render():
    page_hero("任务监控", "实时查看流水线状态、节点耗时与 Agent 置信度", "📊")

    submitted, monitor_tid = task_lookup(button_label="🔍 查询", key_prefix="monitor")

    if monitor_tid:
        sc, state = api_call("GET", f"/api/agent/state/{monitor_tid}")
        if sc != 200 or not state:
            if sc == 0:
                empty_state("🔌", "无法连接后端", "后端服务不可达，请确认后端已启动")
            elif sc == 404:
                empty_state("🔍", "未找到任务",
                            f"任务 <code>{html.escape(monitor_tid)}</code> 不存在或尚未创建")
            else:
                empty_state("⚠️", "查询失败",
                            f"状态码 {sc} · {html.escape(str(state.get('detail', 'Unknown')))}")
        else:
            status_banner(from_state(state), task_id=monitor_tid)

            if state.get("error"):
                error_banner.render(state.get("error_info"))

            # DAG
            st.markdown('<div class="section-title">🔀 流水线 DAG</div>', unsafe_allow_html=True)
            dag.render(
                state.get("current_stage", "planning"),
                state.get("node_timings", {}),
                state.get("correction_active", False),
            )
            # F9: hint when doc_package timing is missing but pipeline appears complete
            timings = state.get("node_timings", {})
            if state.get("completed") and "doc_package" not in timings and timings:
                st.caption("💡 最终打包阶段耗时未记录（任务可能在打包前被终止或超时）")

            # Timing + confidence side by side
            col_t, col_c = st.columns(2)
            with col_t:
                timings = state.get("node_timings", {})
                if timings:
                    st.markdown('<div class="section-title">⏱️ 节点耗时</div>', unsafe_allow_html=True)
                    fig = charts.timing_bar_small(timings)
                    if fig:
                        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

            with col_c:
                confs = state.get("agent_confidences", {})
                if confs:
                    st.markdown('<div class="section-title">🎯 Agent 置信度</div>', unsafe_allow_html=True)
                    fig = charts.confidence_bars(confs)
                    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

            # Detail cards
            st.markdown('<div class="section-title">📋 阶段详情</div>', unsafe_allow_html=True)
            total_tok = sum(state.get("token_usage", {}).values())
            requirement = state.get("requirement", "")
            req_preview = requirement[:60] + "..." if len(requirement) > 60 else requirement

            d1, d2, d3, d4 = st.columns(4)
            with d1:
                stat_card(state.get("current_stage", "?"), "当前阶段")
            with d2:
                stat_card(state.get("fix_count", 0), "修正次数")
            with d3:
                stat_card(total_tok or "-", "Token 消耗")
            with d4:
                stat_card(html.escape(req_preview or "-"), "原始需求", value_size="14px")

            with st.expander("📋 完整状态数据 (JSON)"):
                safe_json(state)

            # Auto-refresh for running tasks (SSE-priority with polling fallback)
            if not state.get("completed") and not state.get("error") and not state.get("correction_active"):
                auto_refresh(
                    monitor_tid,
                    lambda: api_call("GET", f"/api/agent/state/{monitor_tid}/summary")[1],
                    state=state,
                    session_prefix="_monitor",
                )
            else:
                # Task is terminal — stop the SSE EventSource to free resources
                sse_stop(monitor_tid)
    else:
        empty_state("📡", "输入任务 ID 开始监控", "从「任务创建」页面提交新任务后，在此查看实时状态")
