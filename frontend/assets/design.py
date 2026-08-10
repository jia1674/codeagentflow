"""Design tokens and constants shared across the CodeAgentFlow frontend."""

import os

# ── Backend ──
BACKEND = os.environ.get("BACKEND_URL", "http://localhost:8000")

# ── Polling / refresh intervals ──
POLL_INTERVAL = 1.5
STATE_SUMMARY_INTERVAL = 1.2
WS_STALE_AFTER = 4.0
# ── Color palette ──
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

# ── Theme presets (light / dark) for programmatic use ──
THEME = {
    "light": {
        "bg": "#f8fafc",
        "surface": "#ffffff",
        "text_primary": C_DARK,
        "text_secondary": C_GRAY,
        "border": C_BORDER,
    },
    "dark": {
        "bg": "#0f172a",
        "surface": "#1e293b",
        "text_primary": "#f1f5f9",
        "text_secondary": "#94a3b8",
        "border": "#334155",
    },
}

# ── Pipeline DAG definition (must match backend orchestration/graph.py) ──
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

STAGE_LABELS = {node: f"{icon} {label}" for node, icon, label in PIPELINE_NODES}

# ── Provider icons ──
PROVIDER_ICONS = {
    "openai": "🤖", "deepseek": "🐋", "qwen": "☁️",
    "zhipu": "🧠", "moonshot": "🌙", "ollama": "🦙",
}

# ── Error labels ──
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

# ── Fix type / scope labels ──
FIX_TYPE_LABELS = {
    "security": "🔒 安全漏洞", "coverage": "🧪 测试覆盖", "logic": "🧠 逻辑错误",
    "style": "🎨 代码风格", "performance": "⚡ 性能优化", "general": "📋 通用修正",
}

SCOPE_LABELS = {
    "full": "🔄 全量重跑",
    "test_only": "🧪 仅重新测试",
    "doc_only": "📝 仅更新文档",
    "config": "⚙️ 仅配置变更",
}
