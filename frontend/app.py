"""
CodeAgentFlow · 多 Agent 协同研发自动化系统
"""

from __future__ import annotations

import importlib

import streamlit as st

from frontend.assets.style import inject_css
from frontend.components.layout.page_registry import default, get as get_page
from frontend.components.layout.sidebar import render as render_sidebar
from frontend.utils.session import init_session

# ── Page config ──
st.set_page_config(
    page_title="CodeAgentFlow",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded",
    menu_items={"About": "CodeAgentFlow · 多 Agent 协同研发自动化系统"},
)

# ── One-time setup (first-run detection) ──
if not st.session_state.get("_session_initialized"):
    init_session()
    st.session_state["_session_initialized"] = True
inject_css()

# ═══════════════════════════════════════════════════════════════════
# SIDEBAR
# ═══════════════════════════════════════════════════════════════════

page_key = render_sidebar()

# ═══════════════════════════════════════════════════════════════════
# PAGE ROUTER (driven by page_registry — single source of truth)
# ═══════════════════════════════════════════════════════════════════


def _safe_render(label: str, module_path: str):
    """Error boundary: catch render-time exceptions, use error_banner component."""
    try:
        mod = importlib.import_module(f"frontend.{module_path}")
        mod.render()
    except Exception as exc:
        from frontend.components.error_banner import render as error_banner

        error_banner({
            "code": "PAGE_RENDER_ERROR",
            "message": f"{label}: {str(exc)}",
        })


page_def = get_page(page_key)
if page_def is None:
    st.warning(f"未知页面: {page_key}，默认显示项目总览")
    page_def = default()

_safe_render(page_def.label, page_def.module)
