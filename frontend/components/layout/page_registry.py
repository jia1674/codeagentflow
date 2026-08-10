"""Single source of truth for page definitions.

Sidebar radio, routing, and navigation all derive from this registry.
Adding a new page only requires one new ``PageDef`` entry here.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PageDef:
    """Definition of one navigable page."""

    key: str          # stable machine-readable key (used for routing)
    label: str        # sidebar radio label (with emoji)
    icon: str         # emoji icon for breadcrumbs / hero
    short: str        # compact label for small spaces
    module: str       # dotted import path under frontend.pages


# ── Registry (order matters — drives sidebar radio ordering) ──
PAGES: tuple[PageDef, ...] = (
    PageDef(key="dashboard",    label="🏠 项目总览",   icon="🏠", short="总览", module="pages.dashboard"),
    PageDef(key="task_create",  label="🚀 任务创建",   icon="🚀", short="创建", module="pages.task_create"),
    PageDef(key="task_monitor", label="📊 任务监控",   icon="📊", short="监控", module="pages.task_monitor"),
    PageDef(key="delivery",     label="📦 交付物查看", icon="📦", short="交付", module="pages.delivery_view"),
    PageDef(key="trust",        label="🛡️ 信任看板",   icon="🛡️", short="信任", module="pages.trust_dashboard"),
)

# Lookup tables (built once at import)
_BY_KEY: dict[str, PageDef] = {p.key: p for p in PAGES}
_BY_LABEL: dict[str, PageDef] = {p.label: p for p in PAGES}
_LABELS: list[str] = [p.label for p in PAGES]
_KEYS: list[str] = [p.key for p in PAGES]
_DEFAULT: PageDef = PAGES[0]  # dashboard is the landing page


def get(key: str) -> PageDef | None:
    """Look up a page by its stable key."""
    return _BY_KEY.get(key)


def get_by_label(label: str) -> PageDef | None:
    """Look up a page by its sidebar radio label (legacy fallback)."""
    return _BY_LABEL.get(label)


def labels() -> list[str]:
    """Return sidebar radio labels in registry order."""
    return _LABELS


def keys() -> list[str]:
    """Return page keys in registry order."""
    return _KEYS


def default() -> PageDef:
    """Return the default (landing) page."""
    return _DEFAULT
