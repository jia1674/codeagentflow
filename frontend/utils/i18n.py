"""Minimal i18n foundation for CodeAgentFlow.

Currently provides Chinese (zh) locale only.  When additional locales are
added, switch via ``st.session_state.locale`` and call ``set_locale()``.

Usage:
    from frontend.utils.i18n import t
    st.button(t("submit_task"))  # → "🚀 提交任务"
"""

from __future__ import annotations

import streamlit as st

# ── Default locale strings (Chinese) ──
# Organized by UI surface.  Add keys here when wiring t() into new components.
_ZH: dict[str, str] = {
    # ── Status banner (components/shared/status_banner.py) ──
    "status_running": "🔄 流水线运行中",
    "status_completed": "✅ 流水线已完成",
    "status_error": "⚠️ 执行异常",
    "status_hitl": "🛑 等待人工修正介入",
    "status_clarify": "💬 需要澄清需求",

    # ── Sidebar (components/layout/sidebar.py) ──
    "sidebar_subtitle": "多 Agent 协同研发",
    "sidebar_backend_online": "后端在线",
    "sidebar_backend_offline": "后端离线",
    "sidebar_dark_mode": "🌙 暗色模式",
    "sidebar_pipeline": "流水线",
    "sidebar_models": "模型中心",
    "sidebar_current_task": "当前任务",
    "sidebar_nav_label": "导航",

    # ── Dashboard (pages/dashboard.py) ──
    "dashboard_title": "项目总览",
    "dashboard_subtitle": "多 Agent 协同研发自动化系统 · 实时流水线状态一览",
    "dashboard_total_tasks": "总任务数",
    "dashboard_success_rate": "成功率",
    "dashboard_active_agents": "活跃 Agent 类型",
    "dashboard_avg_daily": "日均任务",
    "dashboard_recent_tasks": "最近任务",
    "dashboard_trust_overview": "Agent 信任概览",
    "dashboard_quick_actions": "快捷操作",
    "dashboard_new_task": "新建研发任务",
    "dashboard_view_trust": "查看完整信任看板 →",
    "dashboard_no_tasks": "暂无任务记录",
    "dashboard_no_tasks_hint": "前往「任务创建」页面提交第一个研发任务",
    "dashboard_loading_failed": "无法加载",

    # ── Shared components ──
    "task_lookup_label": "任务 ID",
    "task_lookup_placeholder": "输入任务 ID...",
    "task_lookup_button": "🔍 加载",
    "empty_state_loading": "加载中…",
    "empty_state_no_data": "暂无数据",

    # ── Task create (pages/task_create.py) ──
    "create_title": "任务创建",
    "create_subtitle": "输入研发需求，启动多 Agent 协同流水线",
    "create_requirement_label": "研发需求",
    "create_requirement_placeholder": "请详细描述你的研发需求...",
    "create_submit": "🚀 提交任务",
    "create_mock_toggle": "Mock 演示模式",
    "create_mock_help": "开启：预脚本响应，无需 API Key | 关闭：真实 LLM API 调用",
    "create_provider_label": "厂商",
    "create_model_label": "模型",
    "create_pipeline_preview": "流水线预览",

    # ── Task monitor (pages/task_monitor.py) ──
    "monitor_title": "任务监控",
    "monitor_subtitle": "实时查看流水线执行状态与节点进度",
    "monitor_current_stage": "当前阶段",
    "monitor_elapsed": "耗时",
    "monitor_fix_count": "修正次数",

    # ── Delivery view (pages/delivery_view.py) ──
    "delivery_title": "交付物查看",
    "delivery_subtitle": "查看 Agent 流水线产出的代码、测试、扫描报告、评审意见、文档与仲裁记录",
    "delivery_not_found": "未找到交付物",
    "delivery_download": "📥 下载交付物",
    "delivery_no_file": "无法获取交付物文件，可能已被清理或后端不可达",

    # ── Trust dashboard (pages/trust_dashboard.py) ──
    "trust_title": "信任看板",
    "trust_subtitle": "Agent 执行质量与信任评分追踪",
    "trust_no_data": "尚无信任数据 — 请先执行流水线任务",
}

# All supported locale sets point to the same dict until more locales exist.
_LOCALES: dict[str, dict[str, str]] = {"zh": _ZH}


def t(key: str, **kwargs) -> str:
    """Look up a localized string by key, with optional format args."""
    locale = st.session_state.get("locale", "zh")
    strings = _LOCALES.get(locale, _ZH)
    text = strings.get(key, key)
    if kwargs:
        return text.format(**kwargs)
    return text


def available_locales() -> list[str]:
    """Return list of supported locale codes."""
    return list(_LOCALES.keys())


def set_locale(code: str):
    """Switch locale. Resets to 'zh' if code is unknown."""
    if code in _LOCALES:
        st.session_state["locale"] = code
    else:
        st.session_state["locale"] = "zh"
