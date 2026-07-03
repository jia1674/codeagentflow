"""
CodeAgentFlow · 多 Agent 协同研发自动化系统
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st
import streamlit.components.v1 as components

# ── Page config ─────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="CodeAgentFlow",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded",
    menu_items={
        "About": "CodeAgentFlow · 多 Agent 协同研发自动化系统",
    },
)

BACKEND = os.environ.get("BACKEND_URL", "http://localhost:8000")
POLL_INTERVAL = 1.5
STATE_SUMMARY_INTERVAL = 1.2
WS_STALE_AFTER = 4.0
WS_IDLE_RERUN_INTERVAL = 0.75

# ── Design tokens ───────────────────────────────────────────────────────────

# Primary palette
C_PRIMARY = "#4f46e5"
C_PRIMARY_LIGHT = "#818cf8"
C_PRIMARY_DARK = "#3730a3"
C_SUCCESS = "#10b981"
C_WARNING = "#f59e0b"
C_DANGER = "#ef4444"
C_INFO = "#3b82f6"
C_DARK = "#1e293b"
C_GRAY = "#64748b"
C_LIGHT = "#f1f5f9"
C_WHITE = "#ffffff"
C_BORDER = "#e2e8f0"

# ── Global CSS ──────────────────────────────────────────────────────────────

st.markdown(f"""
<style>
    /* ── Import font ── */
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

    /* ── Root overrides ── */
    html, body, [class*="st-"], .stApp, .stMarkdown, .stText {{
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    }}

    /* ── Hide Streamlit chrome ── */
    #MainMenu {{ visibility: hidden; }}
    header {{ visibility: hidden; }}
    footer {{ visibility: hidden; }}

    /* ── Sidebar ── */
    [data-testid="stSidebar"] {{
        background: linear-gradient(180deg, {C_PRIMARY_DARK} 0%, {C_DARK} 100%);
        border-right: none;
    }}
    [data-testid="stSidebar"] * {{
        color: #e2e8f0 !important;
    }}
    [data-testid="stSidebar"] .stRadio label {{
        padding: 10px 16px;
        border-radius: 10px;
        margin: 2px 0;
        transition: all 0.2s;
    }}
    [data-testid="stSidebar"] .stRadio label:hover {{
        background: rgba(255,255,255,0.08);
    }}
    [data-testid="stSidebar"] .stRadio label:has(input:checked) {{
        background: rgba(129,140,248,0.18);
        border-left: 3px solid {C_PRIMARY_LIGHT};
    }}
    [data-testid="stSidebar"] hr {{
        border-color: rgba(255,255,255,0.1);
    }}

    /* ── Page title ── */
    .page-hero {{
        background: linear-gradient(135deg, {C_PRIMARY} 0%, {C_PRIMARY_DARK} 100%);
        border-radius: 16px;
        padding: 28px 32px;
        margin-bottom: 24px;
        color: white;
        box-shadow: 0 4px 24px rgba(79,70,229,0.25);
    }}
    .page-hero h1 {{
        color: white !important;
        font-weight: 700;
        font-size: 26px;
        margin: 0;
    }}
    .page-hero p {{
        color: rgba(255,255,255,0.85);
        font-size: 15px;
        margin: 6px 0 0 0;
    }}

    /* ── Cards ── */
    .card {{
        background: {C_WHITE};
        border: 1px solid {C_BORDER};
        border-radius: 14px;
        padding: 24px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.04);
        transition: box-shadow 0.2s;
    }}
    .card:hover {{
        box-shadow: 0 4px 16px rgba(0,0,0,0.08);
    }}
    .card-header {{
        font-weight: 600;
        font-size: 15px;
        color: {C_DARK};
        margin-bottom: 12px;
        display: flex;
        align-items: center;
        gap: 8px;
    }}

    /* ── Stat card ── */
    .stat-card {{
        background: {C_WHITE};
        border: 1px solid {C_BORDER};
        border-radius: 14px;
        padding: 20px 24px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.04);
        text-align: center;
    }}
    .stat-value {{
        font-size: 32px;
        font-weight: 700;
        color: {C_PRIMARY};
        line-height: 1.1;
    }}
    .stat-label {{
        font-size: 13px;
        color: {C_GRAY};
        margin-top: 4px;
        font-weight: 500;
    }}

    /* ── Pipeline DAG ── */
    .dag-stage {{
        padding: 16px 10px;
        border-radius: 12px;
        text-align: center;
        font-size: 13px;
        font-weight: 600;
        position: relative;
        transition: all 0.3s ease;
    }}
    .dag-stage .icon {{
        font-size: 22px;
        display: block;
        margin-bottom: 4px;
    }}
    .dag-stage .label {{
        display: block;
        font-size: 12px;
    }}
    .dag-stage .time {{
        display: block;
        font-size: 11px;
        opacity: 0.7;
        margin-top: 2px;
    }}
    .dag-done {{
        background: linear-gradient(135deg, #d1fae5 0%, #a7f3d0 100%);
        border: 2px solid {C_SUCCESS};
        color: #065f46;
    }}
    .dag-active {{
        background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%);
        border: 2px solid {C_WARNING};
        color: #92400e;
        box-shadow: 0 0 0 4px rgba(245,158,11,0.18);
        animation: pulse 2s ease-in-out infinite;
    }}
    .dag-pending {{
        background: {C_LIGHT};
        border: 2px solid #d1d5db;
        color: #9ca3af;
    }}
    .dag-hitl {{
        background: linear-gradient(135deg, #dbeafe 0%, #bfdbfe 100%);
        border: 2px solid {C_INFO};
        color: #1e40af;
        box-shadow: 0 0 0 4px rgba(59,130,246,0.15);
    }}

    @keyframes pulse {{
        0%, 100% {{ box-shadow: 0 0 0 4px rgba(245,158,11,0.18); }}
        50% {{ box-shadow: 0 0 0 10px rgba(245,158,11,0.05); }}
    }}

    /* ── DAG connector ── */
    .dag-connector {{
        display: flex;
        align-items: center;
        justify-content: center;
        color: #d1d5db;
        font-size: 18px;
        padding: 0 2px;
    }}
    .dag-connector.done {{ color: {C_SUCCESS}; }}
    .dag-connector.active {{ color: {C_WARNING}; }}
    .dag-fork, .dag-merge {{
        font-size: 20px;
        font-weight: 700;
    }}
    .dag-fork.done, .dag-merge.done {{ color: {C_PRIMARY_LIGHT}; }}

    /* ── Parallel DAG ── */
    .dag-parallel {{
        padding: 4px 6px;
        display: flex;
        flex-direction: column;
        gap: 3px;
        border: 2px dashed #a5b4fc;
        border-radius: 12px;
    }}
    .dag-parallel.dag-done {{
        border-style: solid;
        border-color: {C_SUCCESS};
        background: linear-gradient(135deg, #d1fae5 0%, #a7f3d0 100%);
    }}
    .dag-parallel.dag-active {{
        border-style: solid;
        border-color: {C_WARNING};
        background: #fef3c7;
        box-shadow: 0 0 0 4px rgba(245,158,11,0.18);
    }}
    .parallel-row {{
        display: flex;
        align-items: center;
        gap: 4px;
        padding: 5px 8px;
        border-radius: 8px;
        background: rgba(255,255,255,0.5);
        font-size: 12px;
        font-weight: 500;
    }}
    .parallel-row .icon {{
        font-size: 16px;
        display: inline;
        margin: 0;
    }}
    .parallel-row .label {{
        flex: 1;
        font-size: 11px;
    }}
    .parallel-row .time {{
        font-size: 10px;
        opacity: 0.7;
    }}

    /* ── Metric cards ── */
    .metric-card {{
        background: {C_WHITE};
        border: 1px solid {C_BORDER};
        border-radius: 14px;
        padding: 18px 20px;
        text-align: center;
        box-shadow: 0 1px 3px rgba(0,0,0,0.04);
    }}
    .metric-card .value {{
        font-size: 28px;
        font-weight: 700;
        background: linear-gradient(135deg, {C_PRIMARY}, {C_PRIMARY_LIGHT});
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        background-clip: text;
    }}
    .metric-card .label {{
        font-size: 12px;
        color: {C_GRAY};
        margin-top: 2px;
    }}

    /* ── Trust card ── */
    .trust-card {{
        background: {C_WHITE};
        border: 1px solid {C_BORDER};
        border-radius: 14px;
        padding: 20px;
        text-align: center;
        box-shadow: 0 1px 3px rgba(0,0,0,0.04);
        transition: all 0.2s;
    }}
    .trust-card:hover {{
        box-shadow: 0 6px 20px rgba(0,0,0,0.08);
        transform: translateY(-2px);
    }}
    .trust-ring {{
        width: 80px;
        height: 80px;
        border-radius: 50%;
        margin: 0 auto 12px auto;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 24px;
        font-weight: 700;
    }}

    /* ── HITL panel ── */
    .hitl-panel {{
        background: linear-gradient(135deg, #eff6ff 0%, #dbeafe 100%);
        border: 2px solid {C_INFO};
        border-radius: 16px;
        padding: 24px;
        margin: 16px 0;
    }}
    .conflict-item {{
        background: {C_WHITE};
        border-left: 4px solid {C_DANGER};
        border-radius: 8px;
        padding: 12px 16px;
        margin: 8px 0;
        box-shadow: 0 1px 3px rgba(0,0,0,0.05);
    }}

    /* ── Tabs ── */
    [data-testid="stTabs"] [data-baseweb="tab"] {{
        font-weight: 500;
        font-size: 14px;
        padding: 10px 20px;
    }}

    /* ── Buttons ── */
    .stButton > button {{
        border-radius: 10px !important;
        font-weight: 600 !important;
        font-size: 14px !important;
        transition: all 0.2s !important;
    }}
    .stButton > button:hover {{
        transform: translateY(-1px);
        box-shadow: 0 4px 12px rgba(0,0,0,0.12);
    }}

    /* ── Text inputs ── */
    [data-baseweb="input"], [data-baseweb="textarea"] {{
        border-radius: 10px !important;
    }}

    /* ── Select boxes ── */
    [data-baseweb="select"] {{
        border-radius: 10px !important;
    }}

    /* ── Expandable ── */
    [data-testid="stExpander"] {{
        border-radius: 12px !important;
        border: 1px solid {C_BORDER} !important;
        box-shadow: none !important;
    }}

    /* ── Status banner ── */
    .status-banner {{
        border-radius: 14px;
        padding: 16px 24px;
        margin: 16px 0;
        font-weight: 600;
        font-size: 15px;
    }}
    .status-success {{ background: #d1fae5; color: #065f46; border: 2px solid {C_SUCCESS}; }}
    .status-warning {{ background: #fef3c7; color: #92400e; border: 2px solid {C_WARNING}; }}
    .status-error {{ background: #fee2e2; color: #991b1b; border: 2px solid {C_DANGER}; }}
    .status-info {{ background: #dbeafe; color: #1e40af; border: 2px solid {C_INFO}; }}
    .status-running {{ background: #ede9fe; color: #5b21b6; border: 2px solid {C_PRIMARY_LIGHT}; }}

    /* ── Empty state ── */
    .empty-state {{
        text-align: center;
        padding: 48px 24px;
        color: {C_GRAY};
    }}
    .empty-state .icon {{
        font-size: 48px;
        margin-bottom: 16px;
        opacity: 0.5;
    }}

    /* ── Section divider ── */
    .section-title {{
        font-weight: 700;
        font-size: 18px;
        color: {C_DARK};
        margin: 24px 0 12px 0;
        padding-bottom: 8px;
        border-bottom: 2px solid {C_LIGHT};
    }}

    /* ── Tooltip / help ── */
    .subtle {{
        color: {C_GRAY};
        font-size: 13px;
    }}

    /* ── Severity badges ── */
    .badge {{
        display: inline-block;
        padding: 3px 10px;
        border-radius: 20px;
        font-size: 12px;
        font-weight: 600;
    }}
    .badge-high {{ background: #fee2e2; color: #991b1b; }}
    .badge-mid {{ background: #fef3c7; color: #92400e; }}
    .badge-low {{ background: #d1fae5; color: #065f46; }}

    /* ── Code blocks ── */
    [data-testid="stCodeBlock"] {{
        border-radius: 12px !important;
    }}

    /* ── Layout helpers ── */
    .form-section {{
        margin-bottom: 20px;
    }}
    .config-section {{
        display: flex;
        flex-direction: column;
        gap: 14px;
    }}

    /* ── Expander compact ── */
    [data-testid="stExpander"] summary {{
        font-size: 13px;
        font-weight: 600;
    }}

    /* ── Error banner ── */
    .error-banner {{
        background: linear-gradient(135deg, #fef2f2 0%, #fee2e2 100%);
        border: 2px solid {C_DANGER};
        border-radius: 14px;
        padding: 20px 24px;
        margin: 16px 0;
    }}
    .error-banner .error-code {{
        display: inline-block;
        background: {C_DANGER};
        color: white;
        font-size: 12px;
        font-weight: 700;
        padding: 4px 12px;
        border-radius: 20px;
        margin-bottom: 8px;
        letter-spacing: 0.5px;
    }}
    .error-banner .error-message {{
        font-size: 14px;
        color: #7f1d1d;
        margin-top: 8px;
        word-break: break-word;
    }}
    .error-banner .error-hint {{
        font-size: 13px;
        color: #92400e;
        margin-top: 10px;
        padding: 10px 14px;
        background: rgba(245,158,11,0.1);
        border-radius: 8px;
        border-left: 3px solid {C_WARNING};
    }}
    .error-banner .error-meta {{
        display: flex;
        gap: 12px;
        align-items: center;
        font-size: 12px;
        color: {C_GRAY};
        margin-top: 10px;
    }}
    .error-banner .error-stage {{
        display: inline-block;
        background: #fee2e2;
        color: #991b1b;
        padding: 2px 10px;
        border-radius: 12px;
        font-weight: 600;
    }}
</style>
""", unsafe_allow_html=True)

# ── Session state ───────────────────────────────────────────────────────────

DEFAULTS: dict = {
    "running": False,
    "current_task_id": None,
    "run_result": None,
    "poll_error": None,
    "live_state": None,
    "correction_submitted": False,
    "nav_page": "🚀 任务创建",
    "use_mock": True,
    "selected_provider": "openai",
    "selected_model": "gpt-4o",
    "mock_route": "golden",
    "api_keys": {},
    "_last_state_poll_ts": 0.0,
    "_last_full_state_ts": 0.0,
}
for k, v in DEFAULTS.items():
    if k not in st.session_state:
        st.session_state[k] = v


# ── Helpers ─────────────────────────────────────────────────────────────────

@st.cache_data(ttl=5)
def backend_health():
    try:
        r = requests.get(f"{BACKEND}/health", timeout=2)
        return r.status_code == 200
    except Exception:
        return False


@st.cache_data(ttl=3600)
def load_model_registry() -> dict:
    try:
        r = requests.get(f"{BACKEND}/api/agent/models", timeout=5)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return {}


@st.cache_resource
def http_session() -> requests.Session:
    """Reuse TCP connections across Streamlit reruns."""
    session = requests.Session()
    session.headers.update({"Connection": "keep-alive"})
    return session


PROVIDER_ICONS = {
    "openai": "🤖", "deepseek": "🐋", "qwen": "☁️",
    "zhipu": "🧠", "moonshot": "🌙", "ollama": "🦙",
}

ERROR_LABELS = {
    "LLM_API_ERROR": ("🌐", "LLM API 错误"),
    "LLM_AUTH_ERROR": ("🔑", "API Key 无效"),
    "LLM_RATE_LIMIT": ("⏳", "API 频率限制"),
    "LLM_TIMEOUT": ("⏱️", "请求超时"),
    "LLM_CONNECTION_ERROR": ("🔌", "连接失败"),
    "LLM_SERVER_ERROR": ("🔥", "LLM 服务异常"),
    "LLM_ALL_EXHAUSTED": ("💥", "所有模型不可用"),
    "PROVIDER_UNKNOWN": ("❓", "未知厂商"),
    "AGENT_ERROR": ("⚠️", "Agent 执行异常"),
}

def api_call(method, path, headers=None, json_body=None, timeout=None, **kwargs) -> tuple[int, dict]:
    url = f"{BACKEND}{path}"
    try:
        session = http_session()
        request_timeout = timeout or (5 if method == "GET" else 15)
        if method == "GET":
            r = session.get(url, params=kwargs, headers=headers or {}, timeout=request_timeout)
        else:
            # Backend now responds quickly (pipeline runs in background)
            r = session.post(url, params=kwargs, json=json_body, headers=headers or {}, timeout=request_timeout)
        ct = r.headers.get("content-type", "")
        return r.status_code, (r.json() if ct.startswith("application/json") else {})
    except requests.ConnectionError:
        return 0, {"detail": "Cannot connect to backend"}
    except requests.Timeout:
        return 0, {"detail": "Request timed out — backend may be overloaded"}
    except Exception as e:
        return 0, {"detail": str(e)}


def _merge_state(base: dict | None, update: dict | None) -> dict:
    merged = dict(base or {})
    for key, value in (update or {}).items():
        if value is not None:
            merged[key] = value
    return merged


def refresh_live_state(task_id: str, *, force: bool = False, full: bool = False) -> dict:
    """Refresh task state with throttling; summary is used for fast runtime polling."""
    now = time.time()
    last_poll = st.session_state.get("_last_state_poll_ts", 0.0)
    if not force and not full and now - last_poll < STATE_SUMMARY_INTERVAL:
        return st.session_state.get("live_state") or {}

    endpoint = f"/api/agent/state/{task_id}" if full else f"/api/agent/state/{task_id}/summary"
    sc, data = api_call("GET", endpoint, timeout=10 if full else 4)
    if sc == 200:
        st.session_state.live_state = _merge_state(st.session_state.get("live_state"), data)
        st.session_state["_last_state_poll_ts"] = now
    else:
        st.session_state.poll_error = data.get("detail", "状态刷新失败")
    return st.session_state.get("live_state") or {}


# ── WebSocket helpers ──────────────────────────────────────────────────────────

def _ws_target(task_id: str) -> str:
    """WebSocket URL for a task."""
    backend_host = BACKEND.replace("http://", "").replace("https://", "")
    return f"ws://{backend_host}/api/agent/ws/{task_id}"


def _ws_inject(task_id: str):
    """Inject a WebSocket listener iframe using only Streamlit-compatible html args."""
    components.html(f"""
    <script>
    if (!window.__cf_ws_alive) {{
        window.__cf_ws_alive = true;
        (function() {{
            var ws = new WebSocket('{_ws_target(task_id)}');
            ws.onopen = function() {{
                sessionStorage.setItem('_cf_ws_status', 'connected');
            }};
            ws.onmessage = function(e) {{
                var events = JSON.parse(sessionStorage.getItem('_cf_ws_ev') || '[]');
                events.push(JSON.parse(e.data));
                if (events.length > 40) events = events.slice(-40);
                sessionStorage.setItem('_cf_ws_ev', JSON.stringify(events));
                sessionStorage.setItem('_cf_ws_ts', Date.now().toString());
            }};
            ws.onclose = function() {{
                sessionStorage.setItem('_cf_ws_status', 'disconnected');
            }};
            ws.onerror = function() {{
                sessionStorage.setItem('_cf_ws_status', 'error');
            }};
        }})();
    }}
    </script>
    """, height=0)


def _ws_read() -> dict:
    """Read accumulated WebSocket events from sessionStorage. Returns {{events, ts, status}}."""
    ctr = st.session_state.get("_ws_read_ctr", 0)
    st.session_state["_ws_read_ctr"] = ctr + 1
    html = """
    <script>
    // force Streamlit to refresh this component body: __CTR__
    var events = sessionStorage.getItem('_cf_ws_ev') || '[]';
    var ts = sessionStorage.getItem('_cf_ws_ts') || '0';
    var status = sessionStorage.getItem('_cf_ws_status') || 'disconnected';
    sessionStorage.setItem('_cf_ws_ev', '[]');
    var out = JSON.stringify({e: JSON.parse(events), t: parseInt(ts), s: status});
    window.parent.postMessage({isStreamlitMessage: true, type: 'streamlit:setComponentValue', value: out}, '*');
    </script>
    """.replace("__CTR__", str(ctr))
    raw = components.html(html, height=0)
    try:
        return json.loads(raw) if raw and isinstance(raw, str) else {"e": [], "t": 0, "s": "disconnected"}
    except Exception:
        return {"e": [], "t": 0, "s": "disconnected"}


PIPELINE_NODES = [
    ("planning", "📋", "规划"),
    ("code_dev", "💻", "编码"),
    ("unit_test", "🧪", "单测"),
    ("parallel", "🔍👀", "扫描 ‖ 评审"),
    ("arbitration", "⚖️", "仲裁"),
    ("correction", "✋", "修正"),
    ("doc_package", "📦", "交付"),
]

PARALLEL_NODES = ["static_scan", "code_review"]

def _parallel_started(stage: str) -> bool:
    """Check if either parallel node has started/completed."""
    return any(stage.startswith(n) for n in PARALLEL_NODES)

STAGE_LABELS = {node: f"{icon} {label}" for node, icon, label in PIPELINE_NODES}


def _stage_started(node: str, stage: str) -> bool:
    if not stage:
        return False
    if node == "correction" and stage.startswith("correction"):
        return True
    if node == "parallel":
        return _parallel_started(stage)
    return stage.startswith(node)


def _severity_badge(level: str) -> str:
    if level in ("heavy", "high"):
        return "badge badge-high"
    if level == "mild":
        return "badge badge-mid"
    return "badge badge-low"


def render_error_banner(error_info: dict | None):
    """Render a structured error card with code, message, stage, and hint."""
    if not error_info or not isinstance(error_info, dict):
        return

    code = error_info.get("code", "AGENT_ERROR")
    icon, label = ERROR_LABELS.get(code, ("⚠️", "未知错误"))
    message = error_info.get("message", "")
    stage = error_info.get("stage", "")
    hint = error_info.get("hint", "")
    stage_label = STAGE_LABELS.get(stage, stage) if stage else ""

    st.markdown(f"""
    <div class="error-banner">
        <div style="display:flex; align-items:center; gap:8px;">
            <span style="font-size:22px;">{icon}</span>
            <span style="font-weight:700; font-size:16px; color:{C_DANGER};">{label}</span>
            <span class="error-code">{code}</span>
        </div>
        <div class="error-message">{message[:500]}</div>
        {f'<div class="error-hint">💡 {hint}</div>' if hint else ''}
        {f'<div class="error-meta"><span class="error-stage">{stage_label}</span><span>此阶段发生异常</span></div>' if stage_label else ''}
    </div>
    """, unsafe_allow_html=True)


def render_dag(current_stage: str, node_timings: dict, hitl_active: bool):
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
                st.markdown(
                    f'<div class="dag-stage dag-parallel {css_class}">'
                    f'<div class="parallel-row"><span class="icon">🔍</span><span class="label">扫描</span>{scan_t}</div>'
                    f'<div class="parallel-row"><span class="icon">👀</span><span class="label">评审</span>{review_t}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            else:
                timing = node_timings.get(node)
                time_html = f'<span class="time">{timing:.1f}s</span>' if isinstance(timing, (int, float)) else ""
                st.markdown(
                    f'<div class="dag-stage {css_class}">'
                    f'<span class="icon">{icon}</span>'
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
                    conn_type = "fork"
                    conn_icon = "⇉"
                elif node == "parallel":
                    conn_type = "merge"
                    conn_icon = "⇇"
                else:
                    conn_type = ""
                    conn_icon = "→"

                if node == "parallel":
                    conn_active = "static_scan" in node_timings and "code_review" in node_timings
                elif node in node_timings:
                    conn_active = True
                elif _stage_started(node, current_stage):
                    conn_active = True
                else:
                    conn_active = False
                conn_class = "done" if conn_active else ""

                st.markdown(
                    f'<div class="dag-connector {conn_class} dag-{conn_type}">{conn_icon}</div>',
                    unsafe_allow_html=True,
                )
            col_idx += 1


def _role_short(role: str) -> str:
    return role.replace("_agent", "").replace("_", " ").title()


# ── Sidebar ─────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("""
    <div style="display:flex; align-items:center; gap:12px; padding:8px 0 20px 0;">
        <div style="
            width:44px; height:44px;
            background: linear-gradient(135deg, #818cf8, #4f46e5);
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

    healthy = backend_health()
    if healthy:
        st.markdown(
            '<div style="background:rgba(16,185,129,0.15); border-radius:8px; padding:8px 12px; '
            'font-size:13px; margin-bottom:16px;">'
            '🟢 <span style="color:#10b981;">后端在线</span>'
            '<span style="float:right; color:#94a3b8;">:8000</span></div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            '<div style="background:rgba(239,68,68,0.15); border-radius:8px; padding:8px 12px; '
            'font-size:13px; margin-bottom:16px;">'
            '🔴 <span style="color:#f87171;">后端离线</span></div>',
            unsafe_allow_html=True,
        )

    page = st.radio(
        "导航",
        ["🚀 任务创建", "📊 任务监控", "📦 交付物查看", "🛡️ 信任看板"],
        key="nav_page",
        label_visibility="collapsed",
    )

    st.markdown("---")
    st.markdown("""
    <div style="font-size:12px; color:#94a3b8; line-height:1.6;">
        <div style="font-weight:600; color:#cbd5e1; margin-bottom:6px;">流水线</div>
        <div>📋 规划 → 💻 编码 → 🧪 单测</div>
        <div>🔍 扫描 → 👀 评审 → ⚖️ 仲裁</div>
        <div style="margin-top:4px;">📝 文档生成</div>
    </div>
    """, unsafe_allow_html=True)

    models = load_model_registry()
    provider_count = len(models)
    model_count = sum(len(v.get("models", [])) for v in models.values())
    st.markdown(f"""
    <div style="margin-top:16px; font-size:12px; color:#64748b; line-height:1.5;">
        <div style="font-weight:600; color:#94a3b8; margin-bottom:6px;">模型中心</div>
        <div>{provider_count} 厂商 · {model_count} 模型</div>
        <div>Mock 演示 / 真实 API</div>
        <div>API Key 动态注入</div>
    </div>
    """, unsafe_allow_html=True)

    st.markdown(
        '<div style="position:fixed; bottom:24px; font-size:11px; color:#475569;">'
        'CodeAgentFlow v0.1.0</div>',
        unsafe_allow_html=True,
    )


# ═══════════════════════════════════════════════════════════════════
# PAGE: 任务创建
# ═══════════════════════════════════════════════════════════════════

if page == "🚀 任务创建":
    # Hero banner
    st.markdown(f"""
    <div class="page-hero">
        <h1>🚀 创建研发任务</h1>
        <p>输入业务需求，8 个 AI Agent 自动协同完成：规划 → 编码 → 单测 → 扫描 ‖ 评审 → 仲裁 → 修正 → 交付</p>
    </div>
    """, unsafe_allow_html=True)

    # ── Input section ──
    col_form, col_config = st.columns([3, 2])

    with col_form:
        st.markdown('<div class="card">', unsafe_allow_html=True)
        st.markdown('<div class="card-header">📝 业务需求</div>', unsafe_allow_html=True)
        requirement = st.text_area(
            "需求描述",
            value="开发一个 FastAPI 用户管理接口，支持分页查询、按角色筛选、邮箱唯一性校验，禁止 SQL 注入",
            height=130,
            placeholder="用中文描述你需要开发的功能，越详细效果越好...",
            label_visibility="collapsed",
        )

        cid1, cid2 = st.columns([5, 2])
        with cid1:
            task_id = st.text_input("任务 ID", value="", placeholder="留空自动生成", label_visibility="collapsed")
        with cid2:
            if st.button("🚀 提交任务", type="primary", disabled=st.session_state.running, use_container_width=True):
                tid = task_id.strip() or f"demo_{datetime.now().strftime('%H%M%S')}"

                headers = {}
                if not st.session_state.use_mock:
                    provider = st.session_state.selected_provider
                    model = st.session_state.selected_model
                    api_key = st.session_state.api_keys.get(provider, "")
                    if api_key:
                        headers["X-API-Key"] = api_key
                    sc, data = api_call(
                        "POST", f"/api/agent/run/{tid}",
                        requirement=requirement, mock="off",
                        provider=provider, model_name=model,
                        headers=headers,
                    )
                else:
                    sc, data = api_call(
                        "POST", f"/api/agent/run/{tid}",
                        requirement=requirement, mock=st.session_state.mock_route,
                    )

                if sc == 200:
                    st.session_state.running = True
                    st.session_state.current_task_id = tid
                    st.session_state.correction_submitted = False
                    st.session_state.poll_error = None
                    st.session_state._last_ws_ts = time.time()
                    st.session_state._ws_status = "connecting"
                    st.session_state._last_state_poll_ts = 0.0
                    st.session_state._last_full_state_ts = 0.0
                    # If backend already completed (e.g. mock mode), keep result
                    if data.get("completed"):
                        st.session_state.run_result = data
                        st.session_state.live_state = data
                    else:
                        st.session_state.run_result = None
                        st.session_state.live_state = None
                    st.rerun()
                else:
                    st.error(f"提交失败: {data.get('detail', 'Unknown error')}")
                    if data.get("error_info"):
                        render_error_banner(data["error_info"])

    with col_config:
        # ── Mock / Real toggle ──
        st.markdown('<div class="card">', unsafe_allow_html=True)
        st.markdown('<div class="card-header">⚙️ 运行模式</div>', unsafe_allow_html=True)
        use_mock = st.toggle("Mock 演示模式", value=st.session_state.use_mock,
                             help="开启：预脚本响应，无需 API Key | 关闭：真实 LLM API 调用")
        st.session_state.use_mock = use_mock

        if use_mock:
            mock_route = st.selectbox(
                "演示路线",
                ["golden (全部通过)", "fix (修复后通过)", "hitl (触发人工介入)"],
                index=0,
                key="mock_route_sel",
            )
            st.session_state.mock_route = mock_route.split(" ")[0]
            st.markdown(
                '<div class="subtle" style="margin-top:6px;">无需 API Key，使用预脚本 LLM 响应</div>',
                unsafe_allow_html=True,
            )
        else:
            # ── Provider selector ──
            models_data = load_model_registry()
            if not models_data:
                st.warning("无法加载模型列表，请确认后端已启动")
            else:
                provider_keys = list(models_data.keys())
                provider_labels = [
                    f"{PROVIDER_ICONS.get(k, '🔌')} {models_data[k]['label']}"
                    for k in provider_keys
                ]

                sel_label = provider_labels[provider_keys.index(st.session_state.selected_provider)] \
                    if st.session_state.selected_provider in provider_keys else provider_labels[0]
                with st.expander(f"🤖 模型: {sel_label}", expanded=True):
                    selected_provider_key = st.selectbox(
                        "厂商",
                        provider_keys,
                        index=provider_keys.index(st.session_state.selected_provider)
                        if st.session_state.selected_provider in provider_keys else 0,
                        format_func=lambda k: f"{PROVIDER_ICONS.get(k, '🔌')} {models_data[k]['label']}",
                        label_visibility="collapsed",
                    )
                    if selected_provider_key != st.session_state.selected_provider:
                        st.session_state.selected_provider = selected_provider_key
                        st.session_state.selected_model = models_data[selected_provider_key]["default_model"]
                        st.rerun()

                    provider_models = models_data[st.session_state.selected_provider]["models"]
                    selected_model = st.selectbox(
                        "模型",
                        provider_models,
                        index=provider_models.index(st.session_state.selected_model)
                        if st.session_state.selected_model in provider_models else 0,
                        label_visibility="collapsed",
                    )
                    st.session_state.selected_model = selected_model

                    provider = st.session_state.selected_provider
                    current_key = st.session_state.api_keys.get(provider, "")
                    api_key_input = st.text_input(
                        "API Key",
                        value=current_key,
                        type="password",
                        placeholder=f"输入 {models_data[provider]['label']} API Key...",
                        key=f"apikey_{provider}",
                        label_visibility="collapsed",
                    )
                    st.session_state.api_keys[provider] = api_key_input

                    st.markdown(
                        f'<div class="subtle" style="margin-top:4px;">'
                        f'Base URL: {models_data[provider]["base_url"]}</div>',
                        unsafe_allow_html=True,
                    )
        st.markdown('</div>', unsafe_allow_html=True)

        # Pipeline preview
        with st.expander("🔄 流水线预览", expanded=False):
            cols_pv = st.columns(7)
            for i, (node, icon, label) in enumerate(PIPELINE_NODES):
                with cols_pv[i]:
                    if node == "parallel":
                        st.markdown(
                            f'<div style="text-align:center; padding:8px 0; border:1px dashed {C_PRIMARY_LIGHT}; border-radius:8px; background:rgba(79,70,229,0.04);">'
                            f'<div style="font-size:18px;">🔍👀</div>'
                            f'<div style="font-size:10px; font-weight:500; color:{C_PRIMARY_LIGHT}; margin-top:2px;">扫描 ‖ 评审</div>'
                            f'<div style="font-size:9px; color:{C_GRAY};">并行</div>'
                            f'</div>',
                            unsafe_allow_html=True,
                        )
                    else:
                        st.markdown(
                            f'<div style="text-align:center; padding:8px 0;">'
                            f'<div style="font-size:20px;">{icon}</div>'
                            f'<div style="font-size:11px; font-weight:500; color:{C_GRAY}; margin-top:2px;">{label}</div>'
                            f'</div>',
                            unsafe_allow_html=True,
                        )

    # ── Runtime monitoring ──
    if st.session_state.running and st.session_state.current_task_id:
        tid = st.session_state.current_task_id

        st.markdown("---")

        state = refresh_live_state(tid)
        current = state.get("current_stage", "planning")
        hitl_active = state.get("correction_active", False)

        # Status banner
        if state.get("error"):
            render_error_banner(state.get("error_info"))
            st.session_state.running = False
        elif hitl_active:
            st.markdown(
                f'<div class="status-banner status-warning">🛑 需要人工介入 — 请检查仲裁结果并提供修正方向</div>',
                unsafe_allow_html=True,
            )
        elif state.get("completed"):
            st.markdown(
                f'<div class="status-banner status-success">✅ 流水线执行完成 — 全部阶段通过</div>',
                unsafe_allow_html=True,
            )
            st.session_state.run_result = state
            st.session_state.running = False
            # Download button (version-aware)
            version = state.get("package_version", 1)
            if state.get("package_zip_path"):
                with open(state["package_zip_path"], "rb") as f:
                    st.download_button(
                        label=f"📥 下载交付物 v{version} (ZIP)",
                        data=f,
                        file_name=f"{tid}_v{version}.zip",
                        mime="application/zip",
                        use_container_width=True,
                    )
                st.caption(f"版本 v{version} · 共 {state.get('fix_count', 0)} 次修正")
        else:
            ws_status = st.session_state.get("_ws_status", "disconnected")
            ws_dot = {"connected": "🟢", "connecting": "🟡"}.get(ws_status, "🔴")
            ws_label = {"connected": "实时", "connecting": "连接中"}.get(ws_status, "轮询")
            st.markdown(
                f'<div class="status-banner status-running">'
                f'🔄 流水线运行中 · 当前: <b>{current}</b> · 修正: {state.get("fix_count", 0)} 次'
                f'<span style="float:right;font-size:12px;">{ws_dot} {ws_label}</span></div>',
                unsafe_allow_html=True,
            )

        # DAG
        if state:
            render_dag(current, state.get("node_timings", {}), hitl_active)

        # Metric cards
        if state:
            m1, m2, m3, m4 = st.columns(4)
            with m1:
                conf_count = len(state.get("agent_confidences", {}))
                st.markdown(
                    f'<div class="metric-card"><div class="value">{conf_count}</div><div class="label">Agent 参与数</div></div>',
                    unsafe_allow_html=True,
                )
            with m2:
                done_count = len(state.get("node_timings", {}))
                st.markdown(
                    f'<div class="metric-card"><div class="value">{done_count}</div><div class="label">已完成阶段</div></div>',
                    unsafe_allow_html=True,
                )
            with m3:
                st.markdown(
                    f'<div class="metric-card"><div class="value">{state.get("fix_count", 0)}</div><div class="label">修正次数</div></div>',
                    unsafe_allow_html=True,
                )
            with m4:
                total_tokens = sum(state.get("token_usage", {}).values()) or 0
                st.markdown(
                    f'<div class="metric-card"><div class="value">{total_tokens}</div><div class="label">Token 消耗</div></div>',
                    unsafe_allow_html=True,
                )

        # Auto-refresh — WebSocket hybrid mode
        if st.session_state.running and not hitl_active and not state.get("completed"):
            # Inject persistent WebSocket listener (survives reruns via fixed key)
            _ws_inject(tid)

            # Read any events pushed from the WebSocket listener
            ws_data = _ws_read()
            ws_events = ws_data.get("e", [])
            ws_status = ws_data.get("s", "disconnected")
            st.session_state["_ws_status"] = ws_status

            if ws_events:
                # Apply latest WS event as partial state update
                latest = ws_events[-1]
                cur = st.session_state.get("live_state") or {}
                if latest.get("current_stage"):
                    cur["current_stage"] = latest["current_stage"]
                if latest.get("node_timings"):
                    cur.setdefault("node_timings", {}).update(latest["node_timings"])
                if latest.get("test_results") is not None:
                    cur["test_results"] = latest["test_results"]
                if latest.get("correction_active") is not None:
                    cur["correction_active"] = latest["correction_active"]
                if latest.get("completed") is not None:
                    cur["completed"] = latest["completed"]
                st.session_state.live_state = cur
                st.session_state["_last_ws_ts"] = time.time()
                st.rerun()

            # Fallback polling when WS is stale; keep it compact to avoid heavy rerenders.
            if time.time() - st.session_state.get("_last_ws_ts", 0) > WS_STALE_AFTER:
                refresh_live_state(tid, force=True)
                time.sleep(POLL_INTERVAL)
            else:
                time.sleep(WS_IDLE_RERUN_INTERVAL)
            st.rerun()

        # ── Correction section ──
        if hitl_active:
            st.markdown('<div class="hitl-panel">', unsafe_allow_html=True)
            st.markdown("### ✋ 人工修正介入")

            report = state.get("arbitration_report") or {}
            if report:
                level = report.get("level", "?")
                sev = report.get("total_severity", "?")
                next_action = report.get("next_action", "?")
                st.markdown(
                    f'<span class="{_severity_badge(level)}">{level.upper()}</span> '
                    f'<span style="margin-left:8px;color:{C_GRAY};">严重度: {sev}</span> '
                    f'<span style="margin-left:8px;color:{C_GRAY};">建议: {next_action}</span>',
                    unsafe_allow_html=True,
                )

                conflicts = report.get("conflicts", [])
                if conflicts:
                    st.markdown("**检测到的冲突**")
                    for c in conflicts:
                        ctype = c.get("type", "unknown")
                        sev = c.get("severity", "?")
                        detail = c.get("detail", "")
                        evidence = c.get("evidence", {})
                        wscore = c.get("weighted_score", 0)

                        # Build evidence-specific rendering
                        evidence_html = ""
                        must_fix = evidence.get("must_fix", [])
                        if must_fix:
                            items = "".join(
                                f'<div style="margin:2px 0;padding:4px 8px;background:#fff0f0;border-radius:4px;">'
                                f'<b>{m.get("file", "")}</b>: {m.get("reason", "")}</div>'
                                for m in must_fix[:8]
                            )
                            evidence_html += f'<div style="margin-top:6px;font-size:12px;">{items}</div>'

                        scan_issues = evidence.get("issues", []) or evidence.get("scan_issues", [])
                        if scan_issues:
                            rows = "".join(
                                f'<tr><td style="padding:2px 6px;font-family:monospace;font-size:11px;">{i.get("file","")}</td>'
                                f'<td style="padding:2px 6px;font-family:monospace;font-size:11px;">{i.get("line","")}</td>'
                                f'<td style="padding:2px 6px;font-size:11px;">{i.get("rule","")}</td>'
                                f'<td style="padding:2px 6px;font-size:11px;">{i.get("message","")[:80]}</td></tr>'
                                for i in scan_issues[:8]
                            )
                            evidence_html += (
                                '<table style="margin-top:6px;width:100%;border-collapse:collapse;font-size:12px;">'
                                '<tr style="background:#1a1a2e;color:#ccc;"><th>文件</th><th>行</th><th>规则</th><th>问题</th></tr>'
                                f'{rows}</table>'
                            )

                        coverage = evidence.get("coverage_estimate")
                        if coverage is not None:
                            pct = f"<b>{coverage:.0%}</b>"
                            color = "#ff4d4f" if coverage < 0.6 else "#faad14"
                            evidence_html += f'<div style="margin-top:4px;font-size:13px;">覆盖率: <span style="color:{color};">{pct}</span>（阈值 60%）</div>'

                        sandbox_err = evidence.get("sandbox_error")
                        if sandbox_err:
                            evidence_html += (
                                f'<div style="margin-top:4px;padding:6px 8px;background:#1a1a2e;border-radius:4px;'
                                f'font-family:monospace;font-size:11px;color:#ff7875;">{sandbox_err[:200]}</div>'
                            )

                        high_count = evidence.get("high_count")
                        if high_count and not scan_issues:
                            evidence_html += f'<div style="margin-top:4px;font-size:13px;">高危问题数: <b>{high_count}</b></div>'

                        st.markdown(f"""
                        <div class="conflict-item">
                            <b>{ctype}</b> &nbsp;
                            <span class="badge badge-high">严重度 {sev}</span>
                            <span style="margin-left:6px;font-size:11px;color:{C_GRAY};">权重分 {wscore:.3f}</span>
                            <div style="margin-top:4px; color:{C_GRAY}; font-size:13px;">{detail}</div>
                            {evidence_html}
                        </div>
                        """, unsafe_allow_html=True)

            # ── Smart suggestions from arbitration ──
            suggested_fix = report.get("suggested_fix", "")
            if suggested_fix:
                st.markdown(f"""<div style="margin-top:8px;padding:8px 12px;background:#e6f7ff;border-left:3px solid #1890ff;border-radius:4px;font-size:13px;">
                💡 <b>AI 修复建议</b><br/>{suggested_fix}</div>""", unsafe_allow_html=True)

            # ── Structured correction form ──
            fix_type_labels = {
                "security": "🔒 安全漏洞", "coverage": "🧪 测试覆盖", "logic": "🧠 逻辑错误",
                "style": "🎨 代码风格", "performance": "⚡ 性能优化", "general": "📋 通用修正",
            }
            cft1, cft2 = st.columns(2)
            with cft1:
                fix_type = st.selectbox(
                    "修正类型",
                    options=list(fix_type_labels.keys()),
                    format_func=lambda x: fix_type_labels.get(x, x),
                    key="fix_type_select",
                )
            with cft2:
                scope_labels = {
                    "full": "🔄 全量重跑",
                    "test_only": "🧪 仅重新测试",
                    "doc_only": "📝 仅更新文档",
                    "config": "⚙️ 仅配置变更",
                }
                fix_scope = st.selectbox(
                    "修正范围",
                    options=["full", "test_only", "doc_only", "config"],
                    format_func=lambda x: scope_labels.get(x, x),
                    key="fix_scope_select",
                )

            # Pre-fill with suggested_fix if input is empty
            default_input = ""
            if "correction_input_init" not in st.session_state and suggested_fix:
                st.session_state["correction_input_init"] = True
                st.session_state["correction_input_prefill"] = suggested_fix

            human_input = st.text_area(
                "输入修正指令（如需修正后重新测试）",
                placeholder="例如：修复 SQL 注入漏洞，补充参数校验，添加单元测试覆盖边界条件...",
                key="correction_input_box",
                value=st.session_state.pop("correction_input_prefill", suggested_fix),
            )

            submitted = st.session_state.get("correction_submitted", False)
            cb1, cb2 = st.columns(2)
            with cb1:
                if st.button("🔧 提交修正并重新测试", type="primary", disabled=submitted, use_container_width=True):
                    sc2, resume_data = api_call("POST", f"/api/agent/resume/{tid}",
                        correction_input=human_input, fix_type=fix_type, fix_scope=fix_scope)
                    if sc2 == 200:
                        st.session_state.correction_submitted = True
                        st.session_state.run_result = resume_data
                        st.session_state.live_state = resume_data
                        sc_label = scope_labels.get(fix_scope, fix_scope)
                        st.success(f"修正指令已提交（{sc_label}），流水线继续执行...")
                        time.sleep(0.5)
                        st.rerun()
                    else:
                        st.error(f"恢复失败: {resume_data.get('detail', '')}")
            with cb2:
                if st.button("✅ 确认通过，生成交付物", type="primary", disabled=submitted, use_container_width=True):
                    sc2, resume_data = api_call("POST", f"/api/agent/resume/{tid}",
                        correction_input="确认通过", confirmed=True)
                    if sc2 == 200:
                        st.session_state.correction_submitted = True
                        st.session_state.run_result = resume_data
                        st.session_state.live_state = resume_data
                        st.success("已确认通过，流水线输出交付物...")
                        time.sleep(0.5)
                        st.rerun()
                    else:
                        st.error(f"恢复失败: {resume_data.get('detail', '')}")

            st.markdown('</div>', unsafe_allow_html=True)

        # Action buttons
        cbtn1, cbtn2, _ = st.columns([1, 1, 4])
        with cbtn1:
            if st.button("🔄 刷新状态", use_container_width=True):
                st.rerun()
        with cbtn2:
            if st.button("📦 查看交付物 →", use_container_width=True):
                st.session_state.running = False
                st.session_state.nav_page = "📦 交付物查看"
                st.rerun()

    # ── Completed summary ──
    if not st.session_state.running and st.session_state.run_result:
        result = st.session_state.run_result
        if result.get("completed") or result.get("status") == "completed" or result.get("current_stage") == "completed":
            st.markdown('<div class="section-title">📋 执行摘要</div>', unsafe_allow_html=True)

            timings = result.get("node_timings", {})
            if timings:
                node_order = [n for n, _, _ in PIPELINE_NODES]
                node_labels = {n: f"{i} {l}" for n, i, l in PIPELINE_NODES}
                # Expand parallel into its sub-nodes for display
                ordered = []
                for n in node_order:
                    if n == "parallel":
                        for sub in ["static_scan", "code_review"]:
                            if sub in timings:
                                ordered.append((f"{sub}\n(并行)", timings[sub]))
                    elif n in timings:
                        ordered.append((n, timings[n]))
                df_times = pd.DataFrame(ordered, columns=["节点", "耗时 (s)"])
                fig = px.bar(
                    df_times, x="节点", y="耗时 (s)",
                    color="耗时 (s)", color_continuous_scale=["#818cf8", "#4f46e5", "#3730a3"],
                )
                fig.update_layout(
                    margin=dict(l=0, r=0, t=30, b=0),
                    height=300,
                    paper_bgcolor="rgba(0,0,0,0)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    font_family="Inter",
                )
                fig.update_xaxes(tickangle=-30)
                st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

            confs = result.get("agent_confidences", {})
            if confs:
                st.markdown('<div class="section-title">🎯 Agent 置信度</div>', unsafe_allow_html=True)
                cols = st.columns(min(len(confs), 6))
                for i, (role, val) in enumerate(confs.items()):
                    with cols[i % len(cols)]:
                        color = C_SUCCESS if val >= 0.7 else C_WARNING if val >= 0.5 else C_DANGER
                        st.markdown(f"""
                        <div class="stat-card" style="padding:16px;">
                            <div style="font-size:11px; color:{C_GRAY}; margin-bottom:4px;">{_role_short(role)}</div>
                            <div style="font-size:28px; font-weight:700; color:{color};">{val:.2f}</div>
                        </div>
                        """, unsafe_allow_html=True)


# ═══════════════════════════════════════════════════════════════════
# PAGE: 任务监控
# ═══════════════════════════════════════════════════════════════════

if page == "📊 任务监控":
    st.markdown(f"""
    <div class="page-hero">
        <h1>📊 任务监控</h1>
        <p>实时查看流水线状态、节点耗时与 Agent 置信度</p>
    </div>
    """, unsafe_allow_html=True)

    st.markdown('<div class="card">', unsafe_allow_html=True)
    cm1, cm2 = st.columns([4, 1])
    with cm1:
        monitor_tid = st.text_input(
            "任务 ID",
            value=st.session_state.get("current_task_id") or "",
            key="monitor_tid",
            placeholder="输入任务 ID 查看状态...",
            label_visibility="collapsed",
        )
    with cm2:
        st.button("🔍 查询", type="primary", use_container_width=True, key="btn_monitor_query")
    st.markdown('</div>', unsafe_allow_html=True)

    if monitor_tid:
        sc, state = api_call("GET", f"/api/agent/state/{monitor_tid}")
        if sc != 200 or not state:
            st.markdown(f"""
            <div class="empty-state">
                <div class="icon">🔍</div>
                <div style="font-size:16px; font-weight:600; margin-bottom:8px;">未找到任务</div>
                <div>任务 <code>{monitor_tid}</code> 不存在或尚未创建</div>
            </div>
            """, unsafe_allow_html=True)
        else:
            if state.get("error"):
                banner_class = "status-error"
                banner_text = "⚠️ 执行异常"
            elif state.get("completed"):
                banner_class = "status-success"
                banner_text = "✅ 流水线已完成"
            elif state.get("correction_active"):
                banner_class = "status-warning"
                banner_text = "🛑 等待人工修正介入"
            else:
                banner_class = "status-running"
                banner_text = "🔄 流水线运行中"
            st.markdown(
                f'<div class="status-banner {banner_class}">{banner_text} · <code>{monitor_tid}</code></div>',
                unsafe_allow_html=True,
            )

            if state.get("error"):
                render_error_banner(state.get("error_info"))

            # DAG
            st.markdown('<div class="section-title">🔀 流水线 DAG</div>', unsafe_allow_html=True)
            render_dag(
                state.get("current_stage", "planning"),
                state.get("node_timings", {}),
                state.get("correction_active", False),
            )

            # Timing + confidence charts side by side
            col_t, col_c = st.columns(2)

            with col_t:
                timings = state.get("node_timings", {})
                if timings:
                    st.markdown('<div class="section-title">⏱️ 节点耗时</div>', unsafe_allow_html=True)
                    t_items = []
                    for k, v in timings.items():
                        label = f"{k}\n(并行)" if k in ("static_scan", "code_review") else k
                        t_items.append({"节点": label, "耗时 (s)": v})
                    df_t = pd.DataFrame(t_items)
                    fig_t = px.bar(
                        df_t, x="节点", y="耗时 (s)", color="耗时 (s)",
                        color_continuous_scale=["#818cf8", "#4f46e5", "#3730a3"],
                    )
                    fig_t.update_layout(
                        height=280, margin=dict(l=0, r=0, t=10, b=0),
                        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                        font_family="Inter",
                    )
                    fig_t.update_xaxes(tickangle=-30)
                    st.plotly_chart(fig_t, use_container_width=True, config={"displayModeBar": False})

            with col_c:
                confs = state.get("agent_confidences", {})
                if confs:
                    st.markdown('<div class="section-title">🎯 Agent 置信度</div>', unsafe_allow_html=True)
                    roles = [_role_short(r) for r in confs]
                    vals = list(confs.values())
                    colors = [
                        C_SUCCESS if v >= 0.7 else C_WARNING if v >= 0.5 else C_DANGER
                        for v in vals
                    ]
                    fig_c = go.Figure()
                    fig_c.add_trace(go.Bar(
                        x=roles, y=vals, marker_color=colors,
                        text=[f"{v:.2f}" for v in vals], textposition="outside",
                        textfont_size=13,
                    ))
                    fig_c.update_layout(
                        yaxis_range=[0, 1.05], yaxis_title="置信度",
                        height=280, margin=dict(l=0, r=0, t=10, b=40),
                        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                        font_family="Inter",
                    )
                    fig_c.add_hline(y=0.7, line_dash="dash", line_color=C_GRAY, opacity=0.5)
                    st.plotly_chart(fig_c, use_container_width=True, config={"displayModeBar": False})

            # Detail cards
            st.markdown('<div class="section-title">📋 阶段详情</div>', unsafe_allow_html=True)
            d1, d2, d3, d4 = st.columns(4)
            with d1:
                st.markdown(
                    f'<div class="stat-card"><div class="stat-value">{state.get("current_stage", "?")}</div><div class="stat-label">当前阶段</div></div>',
                    unsafe_allow_html=True,
                )
            with d2:
                st.markdown(
                    f'<div class="stat-card"><div class="stat-value">{state.get("fix_count", 0)}</div><div class="stat-label">修正次数</div></div>',
                    unsafe_allow_html=True,
                )
            with d3:
                total_tok = sum(state.get("token_usage", {}).values())
                st.markdown(
                    f'<div class="stat-card"><div class="stat-value">{total_tok or "-"}</div><div class="stat-label">Token 消耗</div></div>',
                    unsafe_allow_html=True,
                )
            with d4:
                requirement = state.get("requirement", "")
                req_preview = requirement[:60] + "..." if len(requirement) > 60 else requirement
                st.markdown(
                    f'<div class="stat-card"><div class="stat-value" style="font-size:14px;">{req_preview or "-"}</div><div class="stat-label">原始需求</div></div>',
                    unsafe_allow_html=True,
                )

            with st.expander("📋 完整状态数据 (JSON)"):
                st.json(state)

    else:
        st.markdown(f"""
        <div class="empty-state">
            <div class="icon">📡</div>
            <div style="font-size:16px; font-weight:600; margin-bottom:8px;">输入任务 ID 开始监控</div>
            <div>从「任务创建」页面提交新任务后，在此查看实时状态</div>
        </div>
        """, unsafe_allow_html=True)


# ═══════════════════════════════════════════════════════════════════
# PAGE: 交付物查看
# ═══════════════════════════════════════════════════════════════════

if page == "📦 交付物查看":
    st.markdown(f"""
    <div class="page-hero">
        <h1>📦 交付物查看</h1>
        <p>查看 Agent 流水线产出的代码、测试、扫描报告、评审意见、文档与仲裁记录</p>
    </div>
    """, unsafe_allow_html=True)

    st.markdown('<div class="card">', unsafe_allow_html=True)
    cr1, cr2 = st.columns([4, 1])
    with cr1:
        result_tid = st.text_input(
            "任务 ID",
            value=st.session_state.get("current_task_id") or "",
            key="result_tid",
            placeholder="输入已完成任务的 ID...",
            label_visibility="collapsed",
        )
    with cr2:
        st.button("🔍 加载交付物", type="primary", use_container_width=True, key="btn_delivery_load")
    st.markdown('</div>', unsafe_allow_html=True)

    if result_tid:
        run = st.session_state.get("run_result") or {}
        if st.session_state.get("current_task_id") != result_tid:
            run = {}

        sc, state = api_call("GET", f"/api/agent/state/{result_tid}")
        if sc != 200 or not state:
            st.markdown(f"""
            <div class="empty-state">
                <div class="icon">📭</div>
                <div style="font-size:16px; font-weight:600; margin-bottom:8px;">未找到交付物</div>
                <div>任务 <code>{result_tid}</code> 不存在或尚未执行</div>
            </div>
            """, unsafe_allow_html=True)
        else:
            # Collect outputs: prefer run_result cache, fall back to fresh API state
            outputs = {}
            for key in ["planning_output", "code_dev_output", "unit_test_output",
                        "static_scan_output", "code_review_output", "doc_gen_output"]:
                short = key.replace("_output", "")
                outputs[short] = run.get(key) or state.get(key)
            test_results = run.get("test_results") or state.get("test_results")

            if state.get("error"):
                st.markdown(
                    '<div class="status-banner status-error">⚠️ 流水线执行异常，部分产出可能不完整</div>',
                    unsafe_allow_html=True,
                )
                render_error_banner(state.get("error_info"))
            elif state.get("completed"):
                st.markdown(
                    '<div class="status-banner status-success">✅ 全部阶段完成 — 交付物完整</div>',
                    unsafe_allow_html=True,
                )
                # Download button for completed tasks (version-aware)
                if state.get("package_zip_path"):
                    version = state.get("package_version", 1)
                    with open(state["package_zip_path"], "rb") as f:
                        st.download_button(
                            label=f"📥 下载交付物 v{version} (ZIP)",
                            data=f,
                            file_name=f"{result_tid}_v{version}.zip",
                            mime="application/zip",
                            use_container_width=True,
                        )
            elif state.get("correction_active"):
                st.markdown(
                    '<div class="status-banner status-warning">⚠️ 任务在修正阶段暂停，部分产出可能不完整</div>',
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(
                    '<div class="status-banner status-info">🔄 任务仍在运行中</div>',
                    unsafe_allow_html=True,
                )

            tabs = st.tabs(["📋 规划", "💻 代码", "🧪 测试", "🔍 扫描", "👀 评审", "📝 文档", "⚖️ 仲裁"])

            with tabs[0]:
                plan = outputs.get("planning")
                if plan:
                    if isinstance(plan, dict):
                        sub_tasks = plan.get("sub_tasks", [])
                        if sub_tasks:
                            for idx, task in enumerate(sub_tasks, 1):
                                phase = task.get("phase", "?")
                                desc = task.get("description", "")
                                acc = task.get("acceptance", "")
                                st.markdown(f"""
                                <div class="card" style="margin:8px 0; border-left:4px solid {C_PRIMARY};">
                                    <b>#{idx} {phase}</b>
                                    <div style="margin-top:4px; color:{C_GRAY};">{desc}</div>
                                    <div style="margin-top:2px; font-size:13px; color:{C_SUCCESS};">✓ {acc}</div>
                                </div>
                                """, unsafe_allow_html=True)
                        else:
                            st.json(plan)
                    else:
                        st.markdown(str(plan))
                else:
                    st.markdown('<div class="empty-state"><div class="icon">📋</div><div>尚无规划产出</div></div>', unsafe_allow_html=True)

            with tabs[1]:
                code = outputs.get("code_dev")
                if code:
                    if isinstance(code, dict):
                        files = code.get("files", [])
                        if files:
                            summary = code.get("summary", "")
                            if summary:
                                st.markdown(f'<div class="subtle" style="margin-bottom:12px;">{summary}</div>', unsafe_allow_html=True)
                            for f in files:
                                path = f.get("path", "untitled.py")
                                content = f.get("content", "")
                                lang = f.get("language", "python")
                                st.markdown(f'**📄 {path}**')
                                st.code(content, language=lang or "python")
                        else:
                            st.json(code)
                    else:
                        st.code(str(code), language="python")
                else:
                    st.markdown('<div class="empty-state"><div class="icon">💻</div><div>尚无代码产出</div></div>', unsafe_allow_html=True)

            with tabs[2]:
                tests = outputs.get("unit_test")
                if tests:
                    if isinstance(tests, dict):
                        cov = tests.get("coverage_estimate")
                        if cov is not None:
                            cov_color = C_SUCCESS if cov >= 0.7 else C_WARNING if cov >= 0.4 else C_DANGER
                            st.markdown(
                                f'<div class="stat-card" style="margin-bottom:16px; text-align:left; display:flex; align-items:center; gap:16px;">'
                                f'<span style="font-size:14px; color:{C_GRAY};">预估覆盖率</span>'
                                f'<span style="font-size:32px; font-weight:700; color:{cov_color};">{cov:.0%}</span>'
                                f'</div>',
                                unsafe_allow_html=True,
                            )
                        # ── Sandbox test execution results ──
                        if test_results and isinstance(test_results, dict):
                            tr = test_results
                            if tr.get("skipped"):
                                st.caption(f"⏭️ {tr.get('reason', 'pytest 未安装，测试未实际运行')}")
                            elif tr.get("mock"):
                                st.caption("🔶 Mock 模式 — 测试模拟全部通过")
                            else:
                                passed = tr.get("passed", 0)
                                failed = tr.get("failed", 0)
                                errors = tr.get("errors", 0)
                                total = tr.get("total", 0)
                                all_pass = tr.get("all_passed", False)
                                status_icon = "✅" if all_pass else "❌"
                                status_color = C_SUCCESS if all_pass else C_DANGER
                                st.markdown(
                                    f'<div class="stat-card" style="margin-bottom:16px; text-align:left;">'
                                    f'<div style="display:flex; align-items:center; gap:8px; margin-bottom:8px;">'
                                    f'<span style="font-size:20px;">{status_icon}</span>'
                                    f'<span style="font-weight:700; font-size:16px; color:{status_color};">测试执行结果</span>'
                                    f'</div>'
                                    f'<div style="display:flex; gap:20px;">'
                                    f'<div><span style="font-size:24px; font-weight:700; color:{C_SUCCESS};">{passed}</span><span style="color:{C_GRAY}; font-size:13px;"> 通过</span></div>'
                                    f'<div><span style="font-size:24px; font-weight:700; color:{C_DANGER};">{failed}</span><span style="color:{C_GRAY}; font-size:13px;"> 失败</span></div>'
                                    f'<div><span style="font-size:24px; font-weight:700; color:{C_WARNING};">{errors}</span><span style="color:{C_GRAY}; font-size:13px;"> 错误</span></div>'
                                    f'<div><span style="font-size:24px; font-weight:700; color:{C_GRAY};">{total}</span><span style="color:{C_GRAY}; font-size:13px;"> 总计</span></div>'
                                    f'</div>'
                                    f'</div>',
                                    unsafe_allow_html=True,
                                )
                                failures = tr.get("failures", [])
                                if failures:
                                    st.markdown("**失败详情**")
                                    for i, fb in enumerate(failures, 1):
                                        with st.expander(f"失败 #{i}", expanded=i <= 2):
                                            st.code(fb[:800], language="text")
                        test_code = tests.get("test_code") or tests.get("tests") or tests
                        if isinstance(test_code, str):
                            st.code(test_code, language="python")
                        elif isinstance(test_code, list):
                            for t in test_code:
                                st.code(str(t), language="python")
                        else:
                            st.json(tests)
                    else:
                        st.code(str(tests), language="python")
                else:
                    st.markdown('<div class="empty-state"><div class="icon">🧪</div><div>尚无测试产出</div></div>', unsafe_allow_html=True)

            with tabs[3]:
                scan = outputs.get("static_scan")
                if scan:
                    if isinstance(scan, dict):
                        issues = scan.get("issues", [])
                        high_count = scan.get("high_severity_count", 0)
                        scan_color = C_SUCCESS if high_count == 0 else C_DANGER
                        st.markdown(
                            f'<div style="display:flex; gap:16px; margin-bottom:16px;">'
                            f'<div class="stat-card"><div class="stat-value" style="color:{scan_color};">{high_count}</div><div class="stat-label">高危问题</div></div>'
                            f'</div>',
                            unsafe_allow_html=True,
                        )
                        summary = scan.get("summary", "")
                        if summary:
                            st.markdown(f'<div class="subtle" style="margin-bottom:12px;">{summary}</div>', unsafe_allow_html=True)
                        if issues:
                            st.markdown("**问题清单**")
                            st.dataframe(pd.DataFrame(issues), use_container_width=True)
                        else:
                            st.markdown(
                                '<div class="status-banner status-success" style="margin:8px 0;">✅ 未发现代码质量问题</div>',
                                unsafe_allow_html=True,
                            )
                    else:
                        st.markdown(str(scan))
                else:
                    st.markdown('<div class="empty-state"><div class="icon">🔍</div><div>尚无扫描产出</div></div>', unsafe_allow_html=True)

            with tabs[4]:
                review = outputs.get("code_review")
                if review:
                    if isinstance(review, dict):
                        score = review.get("overall_score", "-")
                        score_color = C_SUCCESS if isinstance(score, (int, float)) and score >= 7 else C_WARNING
                        st.markdown(
                            f'<div class="stat-card" style="margin-bottom:16px; text-align:left; display:flex; align-items:center; gap:16px;">'
                            f'<span style="font-size:14px; color:{C_GRAY};">综合评分</span>'
                            f'<span style="font-size:32px; font-weight:700; color:{score_color};">{score}</span>'
                            f'<span style="color:{C_GRAY};">/ 10</span>'
                            f'</div>',
                            unsafe_allow_html=True,
                        )
                        must_fix = review.get("must_fix", [])
                        if must_fix:
                            st.markdown("**🔴 必须修复**")
                            for item in must_fix:
                                st.markdown(f"""
                                <div class="card" style="margin:4px 0; border-left:4px solid {C_DANGER}; padding:10px 14px; font-size:14px;">
                                    {item}
                                </div>
                                """, unsafe_allow_html=True)
                        suggestions = review.get("suggestions", [])
                        if suggestions:
                            st.markdown("**💡 改进建议**")
                            for item in suggestions:
                                st.markdown(f"""
                                <div class="card" style="margin:4px 0; border-left:4px solid {C_INFO}; padding:10px 14px; font-size:14px;">
                                    {item}
                                </div>
                                """, unsafe_allow_html=True)
                        if not must_fix and not suggestions:
                            st.json(review)
                    else:
                        st.markdown(str(review))
                else:
                    st.markdown('<div class="empty-state"><div class="icon">👀</div><div>尚无评审产出</div></div>', unsafe_allow_html=True)

            with tabs[5]:
                doc = outputs.get("doc_gen")
                if doc:
                    if isinstance(doc, dict):
                        sections = doc.get("sections", [])
                        if sections:
                            doc_tabs_labels = []
                            doc_tabs_content = []
                            for s in sections:
                                title = s.get("title", s.get("heading", "文档"))
                                content = s.get("content", s.get("body", ""))
                                # Map known section titles to icons
                                icon = "📘"
                                if "README" in title.upper():
                                    icon = "📘"
                                elif "API" in title.upper() or "接口" in title:
                                    icon = "🔌"
                                elif "ADVANCED" in title.upper() or "高级" in title or "架构" in title:
                                    icon = "🏗️"
                                doc_tabs_labels.append(f"{icon} {title}")
                                doc_tabs_content.append(content)
                            if doc_tabs_labels:
                                doc_subtabs = st.tabs(doc_tabs_labels)
                                for i, content in enumerate(doc_tabs_content):
                                    with doc_subtabs[i]:
                                        st.markdown(content)
                            else:
                                st.json(doc)
                        else:
                            st.json(doc)
                    else:
                        st.markdown(str(doc))
                else:
                    st.markdown('<div class="empty-state"><div class="icon">📝</div><div>尚无文档产出</div></div>', unsafe_allow_html=True)

            with tabs[6]:
                report = state.get("arbitration_report")
                if report:
                    level = report.get("level", "?")
                    sev = report.get("total_severity", "?")
                    next_action = report.get("next_action", "?")

                    st.markdown(
                        f'<div style="display:flex; gap:12px; margin-bottom:16px;">'
                        f'<div class="stat-card"><div class="stat-value" style="font-size:20px; text-transform:uppercase;">{level}</div><div class="stat-label">判定级别</div></div>'
                        f'<div class="stat-card"><div class="stat-value">{sev}</div><div class="stat-label">严重度总分</div></div>'
                        f'<div class="stat-card"><div class="stat-value" style="font-size:18px;">{next_action}</div><div class="stat-label">路由决策</div></div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

                    conflicts = report.get("conflicts", [])
                    if conflicts:
                        st.markdown("**冲突明细**")
                        for c in conflicts:
                            st.markdown(f"""
                            <div class="card" style="margin:6px 0; border-left:4px solid {C_DANGER};">
                                <b>{c.get("type", "unknown")}</b>
                                <span class="badge badge-high" style="margin-left:8px;">{c.get("severity", "?")}</span>
                                <div style="margin-top:4px; color:{C_GRAY};">{c.get("detail", "")}</div>
                            </div>
                            """, unsafe_allow_html=True)
                    else:
                        st.markdown(
                            '<div class="status-banner status-success">✅ 无冲突 — 所有阶段通过仲裁审核</div>',
                            unsafe_allow_html=True,
                        )

                    st.json(report)
                else:
                    st.markdown('<div class="empty-state"><div class="icon">⚖️</div><div>尚无仲裁报告</div></div>', unsafe_allow_html=True)

            # Trust snapshot
            arb_report = state.get("arbitration_report") or {}
            trust_snap = arb_report.get("agent_trust_snapshot")
            if trust_snap:
                st.markdown('<div class="section-title">🛡️ 仲裁时 Agent 信任快照</div>', unsafe_allow_html=True)
                df_trust = pd.DataFrame([
                    {"Agent": _role_short(r), "成功率": f"{d['recent_success_rate']:.2f}", "衰减因子": d["decay_factor"]}
                    for r, d in trust_snap.items()
                ])
                st.dataframe(df_trust, use_container_width=True, hide_index=True)

    else:
        st.markdown(f"""
        <div class="empty-state">
            <div class="icon">📦</div>
            <div style="font-size:16px; font-weight:600; margin-bottom:8px;">查看流水线产出</div>
            <div>输入已完成任务 ID，查看全部 Agent 的完整交付物（含测试执行结果）</div>
        </div>
        """, unsafe_allow_html=True)


# ═══════════════════════════════════════════════════════════════════
# PAGE: 信任看板
# ═══════════════════════════════════════════════════════════════════

if page == "🛡️ 信任看板":
    st.markdown(f"""
    <div class="page-hero">
        <h1>🛡️ Agent 信任分数看板</h1>
        <p>动态信任评估 · 仲裁加权依据 · 滑动窗口 (最近 5 次) · 默认冷启动值 0.70</p>
    </div>
    """, unsafe_allow_html=True)

    sc, data = api_call("GET", "/api/agent/trust-scores")
    if sc != 200:
        st.error(f"获取信任分数失败: {data.get('detail', 'Unknown')}")
    else:
        # ── Agent trust cards (top row) ──
        agents = list(data.items())
        cols = st.columns(len(agents))

        for i, (role, ts) in enumerate(agents):
            rate = ts["recent_success_rate"]
            effective = ts.get("effective_trust", rate)
            executions = ts["total_executions"]

            if rate >= 0.80:
                ring_color = f"background: conic-gradient({C_SUCCESS} {rate*360}deg, #e5e7eb 0deg);"
                text_color = C_SUCCESS
            elif rate >= 0.60:
                ring_color = f"background: conic-gradient({C_WARNING} {rate*360}deg, #e5e7eb 0deg);"
                text_color = C_WARNING
            else:
                ring_color = f"background: conic-gradient({C_DANGER} {rate*360}deg, #e5e7eb 0deg);"
                text_color = C_DANGER

            inner_size = 56 if rate >= 0.7 else 52
            with cols[i]:
                st.markdown(f"""
                <div class="trust-card">
                    <div class="trust-ring" style="
                        {ring_color}
                        width:90px; height:90px;
                        position: relative;
                    ">
                        <div style="
                            position: absolute;
                            width:{inner_size}px; height:{inner_size}px;
                            background: white;
                            border-radius: 50%;
                            display: flex;
                            align-items: center;
                            justify-content: center;
                            font-size: 22px;
                            font-weight: 700;
                            color: {text_color};
                        ">{rate:.2f}</div>
                    </div>
                    <div style="font-weight:600; font-size:14px; color:{C_DARK}; margin-bottom:4px;">
                        {_role_short(role)}
                    </div>
                    <div style="font-size:12px; color:{C_GRAY};">
                        执行 {executions} 次
                    </div>
                    <div style="font-size:11px; color:{C_GRAY}; margin-top:2px;">
                        衰减因子 {ts['decay_factor']:.2f}
                    </div>
                </div>
                """, unsafe_allow_html=True)

        # ── Charts ──
        st.markdown('<div class="section-title">📈 信任趋势对比</div>', unsafe_allow_html=True)

        agents_short = [_role_short(r) for r, _ in agents]
        rates = [ts["recent_success_rate"] for _, ts in agents]
        effectives = [ts.get("effective_trust", ts["recent_success_rate"]) for _, ts in agents]

        chart_col, table_col = st.columns([3, 2])

        with chart_col:
            fig = go.Figure()
            fig.add_trace(go.Bar(
                name="历史成功率",
                x=agents_short, y=rates,
                marker_color=[
                    C_SUCCESS if r >= 0.7 else C_WARNING if r >= 0.5 else C_DANGER
                    for r in rates
                ],
                text=[f"{r:.2f}" for r in rates], textposition="outside",
                textfont_size=13,
            ))
            fig.add_trace(go.Bar(
                name="有效信任值 (含衰减)",
                x=agents_short, y=effectives,
                marker_color="rgba(99,102,241,0.45)",
                text=[f"{e:.2f}" for e in effectives], textposition="inside",
                textfont_size=12,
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
                "执行次数": [ts["total_executions"] for _, ts in agents],
                "趋势": ["🟢 健康" if r >= 0.7 else "🟡 关注" if r >= 0.5 else "🔴 风险" for r in rates],
            })
            st.dataframe(df, use_container_width=True, hide_index=True)

        # ── Explanation card ──
        st.markdown("---")
        st.markdown("""
        <div class="card" style="background:linear-gradient(135deg, #f8fafc, #f1f5f9);">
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

    if st.button("🔄 刷新信任分数", use_container_width=True):
        st.cache_data.clear()
        st.rerun()
