"""Layout components — sidebar, page registry (single source of truth)."""

from frontend.components.layout.page_registry import (
    PAGES,
    PageDef,
    default,
    get,
    get_by_label,
    keys,
    labels,
)
from frontend.components.layout.sidebar import render as render_sidebar

__all__ = [
    "PAGES",
    "PageDef",
    "default",
    "get",
    "get_by_label",
    "keys",
    "labels",
    "render_sidebar",
]
