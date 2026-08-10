"""Dashboard landing page — KPI overview, recent tasks, agent trust snapshot."""

from __future__ import annotations

import html
from datetime import datetime

import pandas as pd
import streamlit as st

from frontend.components.charts import role_short, trust_ring
from frontend.components.shared.empty_state import render as empty_state
from frontend.components.shared.page_hero import render as page_hero
from frontend.components.shared.stat_card import render as stat_card
from frontend.utils.api import api_call


def render():
    page_hero("项目总览", "多 Agent 协同研发自动化系统 · 实时流水线状态一览", "🏠")

    # Fetch both endpoints once and share with sub-renderers (M19: avoid duplicate calls)
    sc_tasks, tasks_data = api_call("GET", "/api/task/recent?limit=50")
    sc_trust, trust_data = api_call("GET", "/api/agent/trust-scores")

    # ── KPI Row ──
    _render_kpi_row(tasks_data if sc_tasks == 200 else None,
                    trust_data if sc_trust == 200 else None)

    # ── Two-column layout ──
    col_left, col_right = st.columns([3, 2])

    with col_left:
        _render_recent_tasks(tasks_data if sc_tasks == 200 else None)

    with col_right:
        _render_trust_overview(trust_data if sc_trust == 200 else None)
        _render_quick_actions()


# ═══════════════════════════════════════════════════════════════════
# KPI row
# ═══════════════════════════════════════════════════════════════════

def _render_kpi_row(tasks_data: dict | None, trust_data: dict | None):
    """Render 4 KPI cards from pre-fetched data."""
    tasks = (tasks_data or {}).get("data", []) if isinstance(tasks_data, dict) else []
    agents_dict = trust_data if isinstance(trust_data, dict) else {}

    total = len(tasks)
    completed = [t for t in tasks if t.get("status") == "completed"]
    success_rate = len(completed) / max(total, 1)
    active_agents = len(agents_dict)

    # Average tasks per day — simple heuristic
    if tasks and len(tasks) >= 2:
        try:
            first_ts = tasks[-1].get("created_at", "")
            last_ts = tasks[0].get("created_at", "")
            if first_ts and last_ts:
                first_dt = datetime.fromisoformat(first_ts)
                last_dt = datetime.fromisoformat(last_ts)
                days = max((last_dt - first_dt).days, 1)
                avg_per_day = f"{total / days:.1f}"
            else:
                avg_per_day = "-"
        except (ValueError, TypeError):
            avg_per_day = "-"
    else:
        avg_per_day = "-"

    stat_card.render_row([
        (total, "总任务数"),
        (f"{success_rate:.0%}", "成功率"),
        (active_agents, "活跃 Agent 类型"),
        (avg_per_day, "日均任务"),
    ])


# ═══════════════════════════════════════════════════════════════════
# Recent tasks table
# ═══════════════════════════════════════════════════════════════════

def _render_recent_tasks(tasks_data: dict | None):
    st.markdown('<div class="section-title">📋 最近任务</div>', unsafe_allow_html=True)

    if tasks_data is None or not isinstance(tasks_data, dict):
        empty_state("🔌", "无法加载任务列表", "请确认后端已启动", animate=False)
        return

    tasks = (tasks_data.get("data") or [])[:20]  # show 20 most recent
    if not tasks:
        empty_state("📋", "暂无任务记录",
                    "前往「任务创建」页面提交第一个研发任务",
                    animate=True)
        return

    STATUS_MAP = {
        "pending": ("⏳", "等待中"),
        "running": ("🔄", "运行中"),
        "completed": ("✅", "已完成"),
        "paused": ("⏸️", "已暂停"),
        "hitl": ("🛑", "需介入"),
        "failed": ("❌", "失败"),
    }

    rows = []
    for t in tasks[:15]:
        icon, status_label = STATUS_MAP.get(t.get("status", ""), ("❓", t.get("status", "?")))
        req = t.get("raw_requirement", "")[:80]
        created = t.get("created_at", "")
        if created:
            try:
                created_short = created[:16].replace("T", " ")
            except (IndexError, AttributeError):
                created_short = created[:16]
        else:
            created_short = "-"

        rows.append({
            "任务 ID": t.get("task_id", "")[:12],
            "状态": f"{icon} {status_label}",
            "阶段": t.get("current_stage") or "-",
            "需求摘要": req,
            "创建时间": created_short,
        })

    df = pd.DataFrame(rows)
    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "任务 ID": st.column_config.TextColumn(width="small"),
            "状态": st.column_config.TextColumn(width="small"),
            "阶段": st.column_config.TextColumn(width="small"),
            "需求摘要": st.column_config.TextColumn(width="medium"),
            "创建时间": st.column_config.TextColumn(width="small"),
        },
    )

    if st.button("🔄 刷新任务列表", use_container_width=True):
        st.rerun()


# ═══════════════════════════════════════════════════════════════════
# Trust overview (top agents)
# ═══════════════════════════════════════════════════════════════════

def _render_trust_overview(trust_data: dict | None):
    st.markdown('<div class="section-title">🛡️ Agent 信任概览</div>', unsafe_allow_html=True)

    if trust_data is None or not isinstance(trust_data, dict):
        empty_state("🔌", "信任数据不可用", "请确认后端已启动", animate=False)
        return

    agents = list(trust_data.items())
    if not agents:
        st.caption("尚无信任数据 — 请先执行流水线任务")
        return

    # Sort by success rate, show top 3
    agents_sorted = sorted(agents, key=lambda x: x[1].get("recent_success_rate", 0), reverse=True)
    top_agents = agents_sorted[:3]

    cols = st.columns(3)
    for i, (role, ts) in enumerate(top_agents):
        rate = ts.get("recent_success_rate", 0)
        with cols[i]:
            fig = trust_ring(rate, size=100)
            st.plotly_chart(fig, config={"displayModeBar": False}, use_container_width=True)
            st.markdown(
                f'<div style="text-align:center; margin-top:-8px; font-weight:600; font-size:13px;">{role_short(role)}</div>',
                unsafe_allow_html=True,
            )
            st.markdown(
                f'<div style="text-align:center; font-size:12px; color:var(--color-text-secondary);">执行 {ts.get("total_executions", 0)} 次</div>',
                unsafe_allow_html=True,
            )

    # Quick link to full trust dashboard
    if st.button("🛡️ 查看完整信任看板 →", use_container_width=True):
        st.session_state.nav_page = "trust"
        st.rerun()


# ═══════════════════════════════════════════════════════════════════
# Quick actions
# ═══════════════════════════════════════════════════════════════════

def _render_quick_actions():
    st.markdown('<div class="section-title">⚡ 快捷操作</div>', unsafe_allow_html=True)

    if st.button("🚀 新建研发任务", type="primary", use_container_width=True):
        st.session_state.nav_page = "task_create"
        st.rerun()

    # Show current task context if active
    tid = st.session_state.get("current_task_id")
    if tid:
        st.markdown(f"""
        <div style="margin-top:12px; padding:10px 14px; background:rgba(129,140,248,0.08);
             border-radius:8px; border-left:3px solid #818cf8;">
            <div style="font-size:12px; color:var(--color-text-secondary); margin-bottom:4px;">📌 当前活跃任务</div>
            <code style="font-size:12px;">{html.escape(tid[:16])}...</code>
        </div>
        """, unsafe_allow_html=True)
