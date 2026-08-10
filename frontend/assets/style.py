"""Global CSS — injected once via st.markdown with unsafe_allow_html=True.

Architecture:
    CSS custom properties are defined on :root from design.py tokens.
    All component CSS references ``var(--name)`` — no hardcoded hex values.
    Dark mode is handled by ``[data-theme="dark"]`` overrides.
"""

from __future__ import annotations

from frontend.assets.design import (
    C_BORDER, C_DANGER, C_DARK, C_GRAY, C_INFO, C_LIGHT,
    C_PRIMARY, C_PRIMARY_DARK, C_PRIMARY_LIGHT, C_SUCCESS, C_WARNING, C_WHITE,
)

# ═══════════════════════════════════════════════════════════════════
# 1. CSS Custom Properties (:root)
# ═══════════════════════════════════════════════════════════════════

ROOT_CSS = f"""
:root {{
    /* === Brand Colors === */
    --color-primary: {C_PRIMARY};
    --color-primary-light: {C_PRIMARY_LIGHT};
    --color-primary-dark: {C_PRIMARY_DARK};
    --color-success: {C_SUCCESS};
    --color-warning: {C_WARNING};
    --color-danger: {C_DANGER};
    --color-info: {C_INFO};

    /* === Surface Colors === */
    --color-bg: #f8fafc;
    --color-surface: #ffffff;
    --color-surface-hover: #f8fafc;
    --color-surface-raised: #ffffff;

    /* === Text Colors === */
    --color-text-primary: {C_DARK};
    --color-text-secondary: {C_GRAY};
    --color-text-tertiary: #94a3b8;
    --color-text-inverse: #ffffff;
    --color-text-on-primary: #ffffff;

    /* === Border Colors === */
    --color-border: {C_BORDER};
    --color-border-light: #f1f5f9;
    --color-border-focus: {C_PRIMARY_LIGHT};

    /* === Status Backgrounds === */
    --color-bg-success: #d1fae5;
    --color-bg-warning: #fef3c7;
    --color-bg-danger: #fee2e2;
    --color-bg-info: #dbeafe;
    --color-bg-running: #ede9fe;

    /* === Sidebar Colors === */
    --sidebar-bg-start: {C_PRIMARY_DARK};
    --sidebar-bg-end: {C_DARK};
    --sidebar-text: #e2e8f0;
    --sidebar-text-muted: #94a3b8;
    --sidebar-hover: rgba(255,255,255,0.08);
    --sidebar-active: rgba(129,140,248,0.18);

    /* === Typography === */
    --font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    --font-size-xs: 11px;
    --font-size-sm: 12px;
    --font-size-base: 14px;
    --font-size-md: 15px;
    --font-size-lg: 18px;
    --font-size-xl: 22px;
    --font-size-2xl: 26px;
    --font-size-3xl: 32px;
    --font-weight-normal: 400;
    --font-weight-medium: 500;
    --font-weight-semibold: 600;
    --font-weight-bold: 700;

    /* === Spacing === */
    --space-xs: 4px;
    --space-sm: 8px;
    --space-md: 12px;
    --space-lg: 16px;
    --space-xl: 20px;
    --space-2xl: 24px;
    --space-3xl: 32px;

    /* === Border Radii === */
    --radius-sm: 8px;
    --radius-md: 10px;
    --radius-lg: 12px;
    --radius-xl: 14px;
    --radius-2xl: 16px;
    --radius-full: 9999px;

    /* === Shadows === */
    --shadow-sm: 0 1px 2px rgba(0,0,0,0.04);
    --shadow-md: 0 4px 12px rgba(0,0,0,0.08);
    --shadow-lg: 0 6px 20px rgba(0,0,0,0.10);
    --shadow-primary: 0 4px 24px rgba(79,70,229,0.25);

    /* === Transitions === */
    --transition-fast: 0.15s ease;
    --transition-normal: 0.2s ease;
    --transition-slow: 0.3s ease;

    /* === KPI Card (unified metric-card + stat-card) === */
    --kpi-value-size: 28px;
    --kpi-value-weight: 700;
    --kpi-label-size: 12px;
    --kpi-label-color: {C_GRAY};
    --kpi-padding: 18px 20px;

    /* === DAG === */
    --dag-border-radius: var(--radius-lg);
    --dag-pulse-color: rgba(245,158,11,0.18);

    /* === Z-Index Scale === */
    --z-sidebar: 100;
    --z-overlay: 200;
    --z-modal: 300;
    --z-toast: 400;
}}
"""

# ═══════════════════════════════════════════════════════════════════
# 2. Dark Mode
# ═══════════════════════════════════════════════════════════════════

DARK_MODE_CSS = """
/* Streamlit native dark theme + manual .theme-dark override */
[data-theme="dark"],
.theme-dark [data-testid="stAppViewContainer"] {
    --color-bg: #0f172a;
    --color-surface: #1e293b;
    --color-surface-hover: #334155;
    --color-surface-raised: #1e293b;

    --color-text-primary: #f1f5f9;
    --color-text-secondary: #94a3b8;
    --color-text-tertiary: #64748b;

    --color-border: #334155;
    --color-border-light: #1e293b;

    --color-bg-success: rgba(16,185,129,0.15);
    --color-bg-warning: rgba(245,158,11,0.15);
    --color-bg-danger: rgba(239,68,68,0.15);
    --color-bg-info: rgba(59,130,246,0.15);
    --color-bg-running: rgba(139,92,246,0.15);

    --sidebar-bg-start: #0f172a;
    --sidebar-bg-end: #020617;
    --sidebar-text: #e2e8f0;
    --sidebar-text-muted: #64748b;

    --shadow-sm: 0 1px 2px rgba(0,0,0,0.3);
    --shadow-md: 0 4px 12px rgba(0,0,0,0.4);
    --shadow-lg: 0 6px 20px rgba(0,0,0,0.5);
    --shadow-primary: 0 4px 24px rgba(99,102,241,0.3);
}
"""

# ═══════════════════════════════════════════════════════════════════
# 3. Reduced Motion
# ═══════════════════════════════════════════════════════════════════

REDUCED_MOTION_CSS = """
@media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
        animation-duration: 0.01ms !important;
        animation-iteration-count: 1 !important;
        transition-duration: 0.01ms !important;
        scroll-behavior: auto !important;
    }
    .dag-active {
        animation: none !important;
        box-shadow: 0 0 0 4px rgba(245,158,11,0.18) !important;
    }
    .skeleton {
        animation: none !important;
        background: var(--color-border) !important;
    }
}
"""

# ═══════════════════════════════════════════════════════════════════
# 4. Focus Styles (Keyboard Navigation)
# ═══════════════════════════════════════════════════════════════════

FOCUS_CSS = """
:focus-visible {
    outline: 2px solid var(--color-border-focus) !important;
    outline-offset: 2px !important;
    border-radius: 3px !important;
}

[data-baseweb="input"]:focus-within,
[data-baseweb="textarea"]:focus-within,
[data-baseweb="select"]:focus-within {
    box-shadow: 0 0 0 2px var(--color-border-focus) !important;
    border-color: var(--color-primary-light) !important;
}

.stButton > button:focus-visible {
    box-shadow: 0 0 0 3px var(--color-border-focus) !important;
}
"""

# ═══════════════════════════════════════════════════════════════════
# 5. Unified KPI Card (replaces .metric-card + .stat-card)
# ═══════════════════════════════════════════════════════════════════

KPI_CARD_CSS = """
/* Unified KPI card — backward-compatible with .metric-card / .stat-card */
.kpi-card,
.metric-card,
.stat-card {
    background: var(--color-surface);
    border: 1px solid var(--color-border);
    border-radius: var(--radius-xl);
    padding: var(--kpi-padding);
    text-align: center;
    box-shadow: var(--shadow-sm);
    transition: box-shadow var(--transition-normal), transform var(--transition-normal);
}
.kpi-card:hover,
.metric-card:hover,
.stat-card:hover {
    box-shadow: var(--shadow-md);
}

/* Value — solid color by default */
.kpi-value,
.stat-card .stat-value {
    font-size: var(--kpi-value-size);
    font-weight: var(--kpi-value-weight);
    color: var(--color-primary);
    line-height: 1.1;
}

/* Value — gradient variant (legacy metric-card look) */
.metric-card .value {
    font-size: var(--kpi-value-size);
    font-weight: var(--kpi-value-weight);
    background: linear-gradient(135deg, var(--color-primary), var(--color-primary-light));
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    background-clip: text;
    line-height: 1.1;
}

/* Label */
.kpi-label,
.metric-card .label,
.stat-card .stat-label {
    font-size: var(--kpi-label-size);
    color: var(--kpi-label-color);
    margin-top: 4px;
    font-weight: var(--font-weight-medium);
}
"""

# ═══════════════════════════════════════════════════════════════════
# 6. Skeleton Loading Placeholders
# ═══════════════════════════════════════════════════════════════════

SKELETON_CSS = """
.skeleton {
    background: linear-gradient(
        90deg,
        var(--color-border) 25%,
        var(--color-border-light) 50%,
        var(--color-border) 75%
    );
    background-size: 200% 100%;
    animation: skeleton-shimmer 1.5s ease-in-out infinite;
    border-radius: var(--radius-md);
}
.skeleton-text {
    height: 14px;
    margin: 6px 0;
    border-radius: var(--radius-sm);
}
.skeleton-title {
    height: 20px;
    width: 60%;
    margin: 8px 0;
    border-radius: var(--radius-sm);
}
.skeleton-card {
    height: 120px;
    border-radius: var(--radius-xl);
}
.skeleton-circle {
    border-radius: 50%;
}

@keyframes skeleton-shimmer {
    0%   { background-position: 200% 0; }
    100% { background-position: -200% 0; }
}
"""

# ═══════════════════════════════════════════════════════════════════
# 7. Entrance Animations
# ═══════════════════════════════════════════════════════════════════

ANIMATION_CSS = """
@keyframes fade-in-up {
    from { opacity: 0; transform: translateY(12px); }
    to   { opacity: 1; transform: translateY(0); }
}
@keyframes fade-in {
    from { opacity: 0; }
    to   { opacity: 1; }
}
@keyframes pulse-ring {
    0%, 100% { box-shadow: 0 0 0 4px rgba(245,158,11,0.18); }
    50%      { box-shadow: 0 0 0 10px rgba(245,158,11,0.05); }
}

.animate-fade-in {
    animation: fade-in var(--transition-slow) ease forwards;
}
.animate-fade-in-up {
    animation: fade-in-up var(--transition-slow) ease forwards;
}
"""

# ═══════════════════════════════════════════════════════════════════
# 8. Responsive Media Queries
# ═══════════════════════════════════════════════════════════════════
#
# NOTE: Streamlit does not expose user-facing CSS classes for its column
# layout engine.  The ``[data-testid]`` selectors below are the ONLY
# supported way to override column stacking behaviour in responsive
# breakpoints.  If a Streamlit upgrade changes these testids the media
# queries silently degrade (columns stop force-stacking on narrow
# viewports) without breaking the rest of the UI.

RESPONSIVE_CSS = """
@media (max-width: 900px) {
    /* Force column stacking — Streamlit internal testids (see note above) */
    [data-testid="stHorizontalBlock"] > [data-testid="stVerticalBlockBorderWrapper"] {
        min-width: 100% !important;
        max-width: 100% !important;
        flex: 0 0 100% !important;
    }

    .card, .kpi-card, .metric-card, .stat-card {
        padding: 16px !important;
    }
    .page-hero {
        padding: 20px 24px !important;
    }
    .page-hero h1 {
        font-size: 22px !important;
    }
    .stButton > button {
        width: 100% !important;
    }
    .dag-stage {
        padding: 10px 6px !important;
    }
    .dag-stage .icon {
        font-size: 18px !important;
    }
    .dag-stage .label {
        font-size: 10px !important;
    }
    .dag-connector {
        font-size: 14px !important;
        padding: 0 1px !important;
    }
}

@media (max-width: 640px) {
    /* Single-column enforcement */
    [data-testid="stHorizontalBlock"] > [data-testid="stVerticalBlockBorderWrapper"] {
        min-width: 100% !important;
        max-width: 100% !important;
        flex: 0 0 100% !important;
    }

    /* Compact hero */
    .page-hero {
        padding: 16px 20px !important;
        border-radius: var(--radius-lg) !important;
    }
    .page-hero h1 {
        font-size: 20px !important;
    }
    .page-hero p {
        font-size: 13px !important;
    }

    /* Full-width buttons */
    .stButton > button {
        width: 100% !important;
        font-size: 13px !important;
    }

    /* Compact cards */
    .card, .kpi-card, .metric-card, .stat-card {
        padding: 12px 14px !important;
    }

    /* Smaller stat values */
    .stat-card .stat-value {
        font-size: 22px !important;
    }

    /* Compact status banner */
    .status-banner {
        padding: 12px 16px !important;
        font-size: 13px !important;
    }

    /* Compact section titles */
    .section-title {
        font-size: 15px !important;
        margin: 16px 0 8px 0 !important;
    }

    /* DAG horizontal scroll */
    .dag-row {
        overflow-x: auto;
        -webkit-overflow-scrolling: touch;
    }
    .dag-stage {
        padding: 8px 4px !important;
        font-size: 11px !important;
    }
    .dag-stage .icon {
        font-size: 16px !important;
    }
    .dag-stage .label {
        font-size: 9px !important;
    }
    .dag-connector {
        font-size: 12px !important;
        padding: 0 1px !important;
    }

    /* Compact empty state */
    .empty-state {
        padding: 32px 16px !important;
    }
    .empty-state .icon {
        font-size: 36px !important;
    }

    /* Reduce tab font size */
    [data-testid="stTabs"] [data-baseweb="tab"] {
        font-size: 12px !important;
        padding: 8px 12px !important;
    }

    /* Hitl panel compact */
    .hitl-panel {
        padding: 16px !important;
    }

    /* Trust card compact */
    .trust-card {
        padding: 12px !important;
    }

    /* Sidebar narrower */
    [data-testid="stSidebar"] {
        min-width: 220px !important;
    }
}
"""

# ═══════════════════════════════════════════════════════════════════
# 9. Section Dividers
# ═══════════════════════════════════════════════════════════════════

DIVIDER_CSS = """
.section-divider {
    border: none;
    border-top: 1px solid var(--color-border-light);
    margin: 24px 0;
}
.section-divider-heavy {
    border: none;
    border-top: 2px solid var(--color-border);
    margin: 32px 0;
}
"""

# ═══════════════════════════════════════════════════════════════════
# 10. Component CSS (converted to use var(--*) references)
# ═══════════════════════════════════════════════════════════════════

COMPONENT_CSS = """
    /* ── Root overrides ── */
    html, body, [class*="st-"], .stApp, .stMarkdown, .stText {
        font-family: var(--font-family);
    }
    html {
        font-size: 14px;
    }
    body, .stMarkdown, .stText, [data-baseweb="input"], [data-baseweb="textarea"] {
        font-size: var(--font-size-base);
        line-height: 1.6;
    }

    /* ── Hide Streamlit chrome ── */
    #MainMenu { visibility: hidden; }
    header    { visibility: hidden; }
    footer    { visibility: hidden; }

    /* ── Sidebar ── */
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, var(--sidebar-bg-start) 0%, var(--sidebar-bg-end) 100%);
        border-right: none;
    }
    [data-testid="stSidebar"] * {
        color: var(--sidebar-text) !important;
    }
    [data-testid="stSidebar"] .stRadio label {
        padding: 10px 16px;
        border-radius: 10px;
        margin: 2px 0;
        transition: all var(--transition-normal);
    }
    [data-testid="stSidebar"] .stRadio label:hover {
        background: var(--sidebar-hover);
    }
    [data-testid="stSidebar"] .stRadio label:has(input:checked) {
        background: var(--sidebar-active);
        border-left: 3px solid var(--color-primary-light);
    }
    [data-testid="stSidebar"] .stRadio label[data-selected="true"] {
        background: var(--sidebar-active);
        border-left: 3px solid var(--color-primary-light);
    }
    [data-testid="stSidebar"] hr {
        border-color: rgba(255,255,255,0.1);
    }

    /* ── Page hero ── */
    .page-hero {
        background: linear-gradient(135deg, var(--color-primary) 0%, var(--color-primary-dark) 100%);
        border-radius: var(--radius-2xl);
        padding: 28px 32px;
        margin-bottom: 24px;
        color: white;
        box-shadow: var(--shadow-primary);
    }
    .page-hero h1 {
        color: white !important;
        font-weight: var(--font-weight-bold);
        font-size: var(--font-size-2xl);
        margin: 0;
    }
    .page-hero p {
        color: rgba(255,255,255,0.85);
        font-size: var(--font-size-md);
        margin: 6px 0 0 0;
    }

    /* ── Cards ── */
    .card {
        background: var(--color-surface);
        border: 1px solid var(--color-border);
        border-radius: var(--radius-xl);
        padding: var(--space-2xl);
        box-shadow: var(--shadow-sm);
        transition: box-shadow var(--transition-normal);
        animation: fade-in-up 0.4s ease both;
    }
    .card:hover {
        box-shadow: var(--shadow-md);
    }
    .card-header {
        font-weight: var(--font-weight-semibold);
        font-size: var(--font-size-md);
        color: var(--color-text-primary);
        margin-bottom: var(--space-md);
        display: flex;
        align-items: center;
        gap: var(--space-sm);
    }

    /* ── Pipeline DAG ── */
    .dag-stage {
        padding: 16px 10px;
        border-radius: var(--radius-lg);
        text-align: center;
        font-size: 13px;
        font-weight: var(--font-weight-semibold);
        position: relative;
        transition: all var(--transition-slow);
    }
    .dag-stage .icon {
        font-size: var(--font-size-xl);
        display: block;
        margin-bottom: 4px;
    }
    .dag-stage .label {
        display: block;
        font-size: var(--font-size-sm);
    }
    .dag-stage .time {
        display: block;
        font-size: var(--font-size-xs);
        opacity: 0.7;
        margin-top: 2px;
    }
    .dag-done {
        background: var(--color-bg-success);
        border: 2px solid var(--color-success);
        color: var(--color-text-primary);
    }
    .dag-active {
        background: var(--color-bg-warning);
        border: 2px solid var(--color-warning);
        color: var(--color-text-primary);
        box-shadow: 0 0 0 4px var(--dag-pulse-color);
        animation: pulse-ring 2s ease-in-out infinite;
    }
    .dag-pending {
        background: var(--color-border-light);
        border: 2px solid var(--color-border);
        color: var(--color-text-secondary);
    }
    .dag-hitl {
        background: var(--color-bg-info);
        border: 2px solid var(--color-info);
        color: var(--color-text-primary);
        box-shadow: 0 0 0 4px rgba(59,130,246,0.15);
    }

    /* ── DAG connector ── */
    .dag-connector {
        display: flex;
        align-items: center;
        justify-content: center;
        color: #d1d5db;
        font-size: 18px;
        padding: 0 2px;
    }
    .dag-connector.done   { color: var(--color-success); }
    .dag-connector.active { color: var(--color-warning); }
    .dag-fork, .dag-merge {
        font-size: 20px;
        font-weight: var(--font-weight-bold);
    }
    .dag-fork.done, .dag-merge.done { color: var(--color-primary-light); }

    /* ── Parallel DAG ── */
    .dag-parallel {
        padding: 4px 6px;
        display: flex;
        flex-direction: column;
        gap: 3px;
        border: 2px dashed #a5b4fc;
        border-radius: var(--radius-lg);
    }
    .dag-parallel.dag-done {
        border-style: solid;
        border-color: var(--color-success);
        background: linear-gradient(135deg, var(--color-bg-success) 0%, #a7f3d0 100%);
    }
    .dag-parallel.dag-active {
        border-style: solid;
        border-color: var(--color-warning);
        background: #fef3c7;
        box-shadow: 0 0 0 4px var(--dag-pulse-color);
    }
    .parallel-row {
        display: flex;
        align-items: center;
        gap: 4px;
        padding: 5px 8px;
        border-radius: var(--radius-sm);
        background: rgba(255,255,255,0.5);
        font-size: var(--font-size-sm);
        font-weight: var(--font-weight-medium);
    }
    .parallel-row .icon {
        font-size: 16px;
        display: inline;
        margin: 0;
    }
    .parallel-row .label {
        flex: 1;
        font-size: var(--font-size-xs);
    }
    .parallel-row .time {
        font-size: 10px;
        opacity: 0.7;
    }

    /* ── Trust card ── */
    .trust-card {
        background: var(--color-surface);
        border: 1px solid var(--color-border);
        border-radius: var(--radius-xl);
        padding: var(--space-xl);
        text-align: center;
        box-shadow: var(--shadow-sm);
        transition: all var(--transition-normal);
    }
    .trust-card:hover {
        box-shadow: var(--shadow-lg);
        transform: translateY(-2px);
    }
    .trust-ring {
        width: 80px;
        height: 80px;
        border-radius: 50%;
        margin: 0 auto 12px auto;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 24px;
        font-weight: var(--font-weight-bold);
    }

    /* ── HITL panel ── */
    .hitl-panel {
        background: linear-gradient(135deg, #eff6ff 0%, #dbeafe 100%);
        border: 2px solid var(--color-info);
        border-radius: var(--radius-2xl);
        padding: var(--space-2xl);
        margin: 16px 0;
    }
    .conflict-item {
        background: var(--color-surface);
        border-left: 4px solid var(--color-danger);
        border-radius: var(--radius-sm);
        padding: 12px 16px;
        margin: 8px 0;
        box-shadow: var(--shadow-sm);
    }

    /* ── Tabs ── */
    [data-testid="stTabs"] [data-baseweb="tab"] {
        font-weight: var(--font-weight-medium);
        font-size: var(--font-size-base);
        padding: 10px 20px;
    }

    /* ── Buttons ── */
    .stButton > button {
        border-radius: var(--radius-md) !important;
        font-weight: var(--font-weight-semibold) !important;
        font-size: var(--font-size-base) !important;
        transition: all var(--transition-normal) !important;
    }
    .stButton > button:hover {
        transform: translateY(-1px);
        box-shadow: var(--shadow-md);
    }

    /* ── Text inputs ── */
    [data-baseweb="input"], [data-baseweb="textarea"] {
        border-radius: var(--radius-md) !important;
    }

    /* ── Select boxes ── */
    [data-baseweb="select"] {
        border-radius: var(--radius-md) !important;
    }

    /* ── Expander ── */
    [data-testid="stExpander"] {
        border-radius: var(--radius-lg) !important;
        border: 1px solid var(--color-border) !important;
        box-shadow: none !important;
    }
    [data-testid="stExpander"] summary {
        font-size: 13px;
        font-weight: var(--font-weight-semibold);
    }

    /* ── Status banner ── */
    .status-banner {
        border-radius: var(--radius-xl);
        padding: 16px 24px;
        margin: 16px 0;
        font-weight: var(--font-weight-semibold);
        font-size: var(--font-size-md);
    }
    .status-success { background: var(--color-bg-success); color: #065f46; border: 2px solid var(--color-success); }
    .status-warning { background: var(--color-bg-warning); color: #92400e; border: 2px solid var(--color-warning); }
    .status-error   { background: var(--color-bg-danger);  color: #991b1b; border: 2px solid var(--color-danger); }
    .status-info    { background: var(--color-bg-info);    color: #1e40af; border: 2px solid var(--color-info); }
    .status-running { background: var(--color-bg-running); color: #5b21b6; border: 2px solid var(--color-primary-light); }

    /* ── Empty state ── */
    .empty-state {
        text-align: center;
        padding: 48px 24px;
        color: var(--color-text-secondary);
    }
    .empty-state .icon {
        font-size: 48px;
        margin-bottom: 16px;
        opacity: 0.5;
    }

    /* ── Section title ── */
    .section-title {
        font-weight: var(--font-weight-bold);
        font-size: var(--font-size-lg);
        color: var(--color-text-primary);
        margin: 24px 0 12px 0;
        padding-bottom: 8px;
        border-bottom: 2px solid var(--color-border-light);
    }

    /* ── Tooltip / help text ── */
    .subtle {
        color: var(--color-text-secondary);
        font-size: 13px;
    }

    /* ── Severity badges ── */
    .badge {
        display: inline-block;
        padding: 3px 10px;
        border-radius: 20px;
        font-size: var(--font-size-sm);
        font-weight: var(--font-weight-semibold);
    }
    .badge-high { background: var(--color-bg-danger);  color: #991b1b; }
    .badge-mid  { background: var(--color-bg-warning); color: #92400e; }
    .badge-low  { background: var(--color-bg-success); color: #065f46; }

    /* ── Code blocks ── */
    [data-testid="stCodeBlock"] {
        border-radius: var(--radius-lg) !important;
    }

    /* ── Layout helpers ── */
    .form-section {
        margin-bottom: var(--space-xl);
    }
    .config-section {
        display: flex;
        flex-direction: column;
        gap: var(--space-xl);
    }

    /* ── Error banner ── */
    .error-banner {
        background: linear-gradient(135deg, #fef2f2 0%, #fee2e2 100%);
        border: 2px solid var(--color-danger);
        border-radius: var(--radius-xl);
        padding: 20px 24px;
        margin: 16px 0;
    }
    .error-banner .error-code {
        display: inline-block;
        background: var(--color-danger);
        color: white;
        font-size: var(--font-size-sm);
        font-weight: var(--font-weight-bold);
        padding: 4px 12px;
        border-radius: 20px;
        margin-bottom: 8px;
        letter-spacing: 0.5px;
    }
    .error-banner .error-message {
        font-size: var(--font-size-base);
        color: #7f1d1d;
        margin-top: 8px;
        word-break: break-word;
    }
    .error-banner .error-hint {
        font-size: 13px;
        color: #92400e;
        margin-top: 10px;
        padding: 10px 14px;
        background: rgba(245,158,11,0.1);
        border-radius: var(--radius-sm);
        border-left: 3px solid var(--color-warning);
    }
    .error-banner .error-meta {
        display: flex;
        gap: 12px;
        align-items: center;
        font-size: var(--font-size-sm);
        color: var(--color-text-secondary);
        margin-top: 10px;
    }
    .error-banner .error-stage {
        display: inline-block;
        background: #fee2e2;
        color: #991b1b;
        padding: 2px 10px;
        border-radius: var(--radius-lg);
        font-weight: var(--font-weight-semibold);
    }
"""


# ═══════════════════════════════════════════════════════════════════
# Injection
# ═══════════════════════════════════════════════════════════════════

def inject_css():
    """Inject global CSS once at app startup.

    Composes CSS from modular blocks:
      1. :root custom properties (design tokens)
      2. Dark mode overrides
      3. Reduced-motion media query
      4. Focus-visible keyboard nav
      5. Unified KPI card styles
      6. Skeleton loading placeholders
      7. Entrance animation keyframes
      8. Responsive media queries
      9. Section dividers
     10. All component CSS (using var(--*) references)
    """
    import streamlit as st

    # Single <style> block — all CSS (blocks 1-10) wrapped cleanly
    # Per CSS spec, @import must precede all other rules.
    _font_import = '@import url("https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap");'

    full_css = (
        "<style>"
        + _font_import
        + ROOT_CSS
        + DARK_MODE_CSS
        + REDUCED_MOTION_CSS
        + FOCUS_CSS
        + KPI_CARD_CSS
        + SKELETON_CSS
        + ANIMATION_CSS
        + RESPONSIVE_CSS
        + DIVIDER_CSS
        + COMPONENT_CSS
        + "</style>"
    )
    st.markdown(full_css, unsafe_allow_html=True)
