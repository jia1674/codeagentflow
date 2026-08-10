"""Unified status banner — replaces duplicated state→banner logic across pages."""

from __future__ import annotations

import html
from enum import Enum

import streamlit as st

from frontend.utils.i18n import t


class TaskStatus(Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    ERROR = "error"
    HITL = "hitl"
    CLARIFY = "clarify"


def _status_text(status: TaskStatus) -> tuple[str, str]:
    """Return (label, css_class) using i18n lookups."""
    _CONFIG = {
        TaskStatus.RUNNING: (t("status_running"), "status-running"),
        TaskStatus.COMPLETED: (t("status_completed"), "status-success"),
        TaskStatus.ERROR: (t("status_error"), "status-error"),
        TaskStatus.HITL: (t("status_hitl"), "status-warning"),
        TaskStatus.CLARIFY: (t("status_clarify"), "status-warning"),
    }
    return _CONFIG[status]


def from_state(state: dict | None) -> TaskStatus:
    """Derive ``TaskStatus`` enum from a pipeline state dict.

    Priority order: error > completed > correction_active > clarification_active > running.
    """
    if not isinstance(state, dict):
        return TaskStatus.RUNNING
    if state.get("error"):
        return TaskStatus.ERROR
    if state.get("completed"):
        return TaskStatus.COMPLETED
    if state.get("correction_active"):
        return TaskStatus.HITL
    if state.get("clarification_active"):
        return TaskStatus.CLARIFY
    return TaskStatus.RUNNING


def render(status: TaskStatus, *, task_id: str = ""):
    """Render a colored status banner.

    Args:
        status: One of the ``TaskStatus`` enum values.
        task_id: Optional task ID to display in the banner.
    """
    text, css_class = _status_text(status)
    tid_html = f" · <code>{html.escape(task_id)}</code>" if task_id else ""
    st.markdown(
        f'<div class="status-banner {css_class}">{text}{tid_html}</div>',
        unsafe_allow_html=True,
    )
