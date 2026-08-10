"""Trust dashboard page — agent trust scores, trends, and explanation."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend.assets.design import (
    C_DANGER,
    C_GRAY,
    C_SUCCESS,
    C_WARNING,
)
from frontend.components.charts import role_short, trust_ring
from frontend.components.shared.page_hero import render as page_hero
from frontend.utils.api import api_call


def render():
    page_hero("Agent 信任分数看板", "动态信任评估 · 仲裁加权依据 · 滑动窗口 (最近 5 次) · 默认冷启动值 0.70", "🛡️")

    with st.spinner("🔄 正在加载信任数据..."):
        sc, data = api_call("GET", "/api/agent/trust-scores")
    if sc != 200:
        st.error(f"获取信任分数失败: {data.get('detail', 'Unknown')}")
    else:
        agents = list(data.items())
        if not agents:
            st.info("尚无 Agent 信任数据 — 请先执行至少一次流水线任务")
            if st.button("🔄 刷新信任分数", use_container_width=True):
                st.rerun()
            return

        # Explanation card
        st.markdown("""
        <div class="card" style="background:linear-gradient(135deg, #f8fafc, #f1f5f9); margin-bottom:20px;">
            <div class="card-header">💡 信任系统说明</div>
            <div style="display:grid; grid-template-columns:1fr 1fr 1fr; gap:16px; font-size:14px;">
                <div>
                    <b style="color:#4f46e5;">置信度加权</b>
                    <div style="color:#64748b; margin-top:4px;">Agent 自报置信度 × 历史信任值 = 仲裁加权分</div>
                </div>
                <div>
                    <b style="color:#4f46e5;">滑动窗口</b>
                    <div style="color:#64748b; margin-top:4px;">仅统计最近 5 次执行结果，过时数据自动淘汰</div>
                </div>
                <div>
                    <b style="color:#4f46e5;">冷启动保护</b>
                    <div style="color:#64748b; margin-top:4px;">新 Agent 默认信任值 0.70，由 LLM 质量弥补初期不确定性</div>
                </div>
            </div>
        </div>
        """, unsafe_allow_html=True)

        # Wrap agent ring cards at max 6 per row
        COLS_PER_ROW = 6
        for row_start in range(0, len(agents), COLS_PER_ROW):
            row_agents = agents[row_start:row_start + COLS_PER_ROW]
            cols = st.columns(len(row_agents))

            for i, (role, ts) in enumerate(row_agents):
                rate = ts.get("recent_success_rate", 0)
                executions = ts.get("total_executions", 0)

                with cols[i]:
                    # Use extracted trust_ring chart component
                    fig_ring = trust_ring(rate, size=130)
                    st.plotly_chart(fig_ring, config={"displayModeBar": False}, use_container_width=True)

                    # Agent name + stats below the ring
                    st.markdown(f"""
                    <div style="text-align:center; margin-top:-8px;">
                        <div style="font-weight:600; font-size:14px; color:var(--color-text-primary); margin-bottom:4px;">{role_short(role)}</div>
                        <div style="font-size:12px; color:var(--color-text-secondary);">执行 {executions} 次</div>
                        <div style="font-size:11px; color:var(--color-text-secondary); margin-top:2px;">衰减因子 {ts.get('decay_factor', 0):.2f}</div>
                    </div>
                    """, unsafe_allow_html=True)

        # ── Charts ──
        st.markdown('<div class="section-title">📈 信任趋势对比</div>', unsafe_allow_html=True)

        agents_short = [role_short(r) for r, _ in agents]
        rates = [ts.get("recent_success_rate", 0) for _, ts in agents]
        effectives = [ts.get("effective_trust", ts.get("recent_success_rate", 0)) for _, ts in agents]

        chart_col, table_col = st.columns([3, 2])

        with chart_col:
            fig = go.Figure()
            fig.add_trace(go.Bar(
                name="历史成功率", x=agents_short, y=rates,
                marker_color=[
                    C_SUCCESS if r >= 0.7 else C_WARNING if r >= 0.5 else C_DANGER
                    for r in rates
                ],
                text=[f"{r:.2f}" for r in rates], textposition="outside", textfont_size=13,
            ))
            fig.add_trace(go.Bar(
                name="有效信任值 (含衰减)", x=agents_short, y=effectives,
                marker_color="rgba(99,102,241,0.45)",
                text=[f"{e:.2f}" for e in effectives], textposition="auto", textfont_size=12,
            ))
            fig.add_hline(y=0.7, line_dash="dash", line_color=C_GRAY, opacity=0.5,
                          annotation_text="冷启动默认值", annotation_font_size=11)
            fig.add_hline(y=0.3, line_dash="dot", line_color=C_DANGER, opacity=0.3,
                          annotation_text="高风险线", annotation_font_size=10)
            fig.update_layout(
                yaxis_range=[0, 1.08], barmode="group",
                height=360, margin=dict(l=0, r=0, t=10, b=0),
                paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                font_family="Inter",
                legend=dict(orientation="h", yanchor="bottom", y=1.02),
            )
            st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

        with table_col:
            df = pd.DataFrame({
                "Agent": agents_short,
                "历史成功率": [f"{r:.2f}" for r in rates],
                "有效信任值": [f"{e:.2f}" for e in effectives],
                "执行次数": [ts.get("total_executions", 0) for _, ts in agents],
                "趋势": [
                    '<span role="img" aria-label="健康">🟢 健康</span>' if r >= 0.7
                    else '<span role="img" aria-label="关注">🟡 关注</span>' if r >= 0.5
                    else '<span role="img" aria-label="风险">🔴 风险</span>'
                    for r in rates
                ],
            })
            st.dataframe(df, use_container_width=True, hide_index=True)

    if st.button("🔄 刷新信任分数", use_container_width=True):
        st.rerun()
