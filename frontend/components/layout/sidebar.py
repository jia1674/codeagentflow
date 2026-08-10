"""Sidebar rendering — extracted from app.py into a focused module.

Layout zones (top → bottom):
  1. **Brand** — logo + title
  2. **Status** — backend health + dark mode toggle
  3. **Navigation** — page radio (sole nav entry point)
  4. **Task Context** — current task ID + quick-jump buttons (NEW)
  5. **Info** — pipeline diagram + model stats + version
"""

from __future__ import annotations

import html

import streamlit as st

from frontend.assets.design import C_PRIMARY, C_PRIMARY_LIGHT
from frontend.components.layout.page_registry import PAGES, default, keys, labels
from frontend.utils.api import backend_health, load_model_registry


# ── Theme sync script (injected once per sidebar render) ──
_THEME_SYNC_JS = """
<script>
(function() {
    var saved = localStorage.getItem('cf-theme-dark');
    if (saved === 'true') {
        document.documentElement.setAttribute('data-theme', 'dark');
        document.body.classList.add('theme-dark');
    } else if (saved === null) {
        // First visit: detect OS preference
        if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) {
            document.documentElement.setAttribute('data-theme', 'dark');
            document.body.classList.add('theme-dark');
            localStorage.setItem('cf-theme-dark', 'true');
        }
    } else {
        document.documentElement.removeAttribute('data-theme');
        document.body.classList.remove('theme-dark');
    }
})();
</script>
"""


def render() -> str:
    """Render the complete sidebar. Returns the selected page **key**."""
    with st.sidebar:
        _render_brand()
        st.markdown("---")
        _render_status()
        st.markdown("---")
        _render_navigation()
        _render_task_context()
        st.markdown("---")
        _render_info()

    # Backward compat: if nav_page holds an old-style label, migrate to key
    nav = st.session_state.get("nav_page", "")
    if nav and nav not in {p.key for p in PAGES}:
        # Might be an old label — try label lookup
        from frontend.components.layout.page_registry import get_by_label
        matched = get_by_label(nav)
        if matched:
            st.session_state.nav_page = matched.key
            nav = matched.key
        else:
            st.session_state.nav_page = default().key
            nav = default().key
    elif not nav:
        st.session_state.nav_page = default().key
        nav = default().key
    return nav


# ═══════════════════════════════════════════════════════════════════
# Zone 1: Brand
# ═══════════════════════════════════════════════════════════════════

def _render_brand():
    st.markdown(f"""
    <div style="display:flex; align-items:center; gap:12px; padding:8px 0 4px 0;">
        <div style="
            width:44px; height:44px;
            background: linear-gradient(135deg, {C_PRIMARY_LIGHT}, {C_PRIMARY});
            border-radius: 12px;
            display:flex; align-items:center; justify-content:center;
            font-size:22px;
        ">🤖</div>
        <div>
            <div style="font-weight:700; font-size:17px; color:#f1f5f9;">CodeAgentFlow</div>
            <div style="font-size:11px; color:#94a3b8;">多 Agent 协同研发</div>
        </div>
    </div>
    """, unsafe_allow_html=True)


# ═══════════════════════════════════════════════════════════════════
# Zone 2: Status (health + theme)
# ═══════════════════════════════════════════════════════════════════

def _render_status():
    # Health indicator
    healthy = backend_health()
    if healthy:
        st.markdown(
            '<div style="background:rgba(16,185,129,0.15); border-radius:8px; padding:8px 12px; '
            'font-size:13px; margin-bottom:8px;">'
            '🟢 <span style="color:#10b981;">后端在线</span>'
            '<span style="float:right; color:#94a3b8;">:8000</span></div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            '<div style="background:rgba(239,68,68,0.15); border-radius:8px; padding:8px 12px; '
            'font-size:13px; margin-bottom:8px;">'
            '🔴 <span style="color:#f87171;">后端离线</span></div>',
            unsafe_allow_html=True,
        )

    # ── Theme restore from localStorage (injected before toggle widget) ──
    st.markdown(_THEME_SYNC_JS, unsafe_allow_html=True)

    # Dark mode toggle with localStorage persistence
    dark_mode = st.toggle(
        "🌙 暗色模式",
        value=st.session_state.get("theme_dark", False),
        key="theme_dark",
        help="切换深色/浅色主题（偏好将被记住）",
    )
    if dark_mode:
        st.markdown("""
        <script>
        document.documentElement.setAttribute('data-theme', 'dark');
        document.body.classList.add('theme-dark');
        localStorage.setItem('cf-theme-dark', 'true');
        </script>
        """, unsafe_allow_html=True)
    else:
        st.markdown("""
        <script>
        document.documentElement.removeAttribute('data-theme');
        document.body.classList.remove('theme-dark');
        localStorage.setItem('cf-theme-dark', 'false');
        </script>
        """, unsafe_allow_html=True)


# ═══════════════════════════════════════════════════════════════════
# Zone 3: Navigation (sole nav entry point)
# ═══════════════════════════════════════════════════════════════════

def _render_navigation():
    running = st.session_state.get("running", False)
    page_labels = labels()
    page_keys = keys()

    # Build display labels — append live badge to monitor when a task is running
    display_labels = list(page_labels)
    if running:
        for i, key in enumerate(page_keys):
            if key == "task_monitor":
                display_labels[i] = f"{display_labels[i]} 🔵"
                break

    # Map display_label → page key (badge may alter the label)
    _display_to_key: dict[str, str] = dict(zip(display_labels, page_keys))

    # Determine current index from the stable key stored in nav_page
    current_key = st.session_state.get("nav_page", default().key)
    try:
        idx = page_keys.index(current_key)
    except ValueError:
        idx = 0

    selected_label = st.radio(
        "导航",
        display_labels,
        index=idx,
        key="_nav_radio",
        label_visibility="collapsed",
    )
    # Persist the stable key derived from whichever display label was selected
    resolved_key = _display_to_key.get(selected_label, default().key)
    st.session_state.nav_page = resolved_key


# ═══════════════════════════════════════════════════════════════════
# Zone 4: Task Context (NEW)
# ═══════════════════════════════════════════════════════════════════

def _render_task_context():
    tid = st.session_state.get("current_task_id")
    if not tid:
        return
    st.markdown("---")
    st.markdown(f"""
    <div style="font-size:12px; color:#94a3b8; margin-bottom:6px;">
        📌 <b style="color:#cbd5e1;">当前任务</b>
    </div>
    <div style="background:rgba(129,140,248,0.12); border-radius:8px; padding:6px 10px;
         font-family:monospace; font-size:12px; margin-bottom:8px; word-break:break-all; color:#cbd5e1;">
        {html.escape(tid)}
    </div>
    """, unsafe_allow_html=True)

    cc1, cc2 = st.columns(2)
    with cc1:
        if st.button("📊 监控", key="ctx_monitor", use_container_width=True):
            st.session_state.nav_page = "task_monitor"
            st.rerun()
    with cc2:
        if st.button("📦 交付", key="ctx_delivery", use_container_width=True):
            st.session_state.nav_page = "delivery"
            st.rerun()


# ═══════════════════════════════════════════════════════════════════
# Zone 5: Info (pipeline diagram + model stats + version)
# ═══════════════════════════════════════════════════════════════════

def _render_info():
    # Condensed pipeline flow
    st.markdown("""
    <div style="font-size:12px; color:#94a3b8; line-height:1.6; overflow-x:auto; white-space:nowrap;">
        <div style="font-weight:600; color:#cbd5e1; margin-bottom:4px;">流水线</div>
        📋 → 💻 → 🧪 → 🔍‖👀 → ⚖️ → ✋ → 📦
    </div>
    """, unsafe_allow_html=True)

    # Model stats (collapsed by default)
    with st.expander("模型中心", expanded=False):
        models = load_model_registry()
        provider_count = len(models)
        model_count = sum(len(v.get("models", [])) for v in models.values())
        st.caption(f"{provider_count} 厂商 · {model_count} 模型")
        st.caption("Mock 演示 / 真实 API")
        st.caption("API Key 动态注入")

    # Version
    st.markdown(
        '<div style="margin-top:8px; font-size:11px; color:#475569;">'
        'CodeAgentFlow v0.1.0</div>',
        unsafe_allow_html=True,
    )
