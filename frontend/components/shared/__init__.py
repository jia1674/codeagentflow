"""Shared UI primitives — stat cards, banners, heroes, empty states, safe JSON.

Usage::

    from frontend.components.shared import page_hero, stat_card, status_banner
    from frontend.components.shared import TaskStatus, from_state
"""

from frontend.components.shared.empty_state import render as empty_state
from frontend.components.shared.page_hero import render as page_hero
from frontend.components.shared.safe_json import render as safe_json
from frontend.components.shared.stat_card import render as stat_card, render_row
from frontend.components.shared.status_banner import (
    TaskStatus,
    from_state,
    render as status_banner,
)
from frontend.components.shared.task_lookup import render as task_lookup

__all__ = [
    "TaskStatus",
    "empty_state",
    "from_state",
    "page_hero",
    "render_row",
    "safe_json",
    "stat_card",
    "status_banner",
    "task_lookup",
]
