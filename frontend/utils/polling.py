"""Async-safe polling — avoids blocking Streamlit's event loop with time.sleep()."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

import streamlit as st

logger = logging.getLogger(__name__)

# Per-session tracking: {task_id: {"last_hash": ..., "last_ts": ...}}
# We use st.session_state to survive reruns instead of a module-level dict.
_SESSION_KEY = "_cf_poll_tracker"


def _tracker() -> dict:
    """Get-or-create the per-task polling tracker inside session state."""
    if _SESSION_KEY not in st.session_state:
        st.session_state[_SESSION_KEY] = {}
    return st.session_state[_SESSION_KEY]


def _state_fingerprint(state: dict) -> int:
    """Fast hash of the fields that matter for UI updates."""
    test_results = state.get("test_results") or {}
    return hash((
        state.get("current_stage"),
        state.get("completed"),
        state.get("correction_active"),
        state.get("clarification_active"),
        state.get("error"),
        state.get("fix_count"),
        tuple(sorted((state.get("node_timings") or {}).items())),
        len(state.get("agent_confidences") or {}),
        sum((state.get("token_usage") or {}).values()),
        test_results.get("passed"),       # detect test result changes
        test_results.get("failed"),
        test_results.get("all_passed"),
        bool(state.get("arbitration_report")),  # detect new arbitration
    ))


def start_polling(task_id: str, fetch_fn: Callable[[], dict]) -> dict | None:
    """Non-blocking poll with change detection.

    Returns the latest state dict if it changed since last call, or None
    if nothing changed.  Call this at the top of the runtime section —
    it never sleeps and never triggers ``st.rerun()`` on its own.

    Usage::

        state = start_polling(tid, lambda: refresh_live_state(tid))
        if state is None:
            return  # nothing changed, skip the rest
        # ... render the updated state ...
    """
    tracker = _tracker()
    entry = tracker.get(task_id, {"last_hash": None, "last_poll": 0.0})

    # Throttle: don't hit backend more than once per poll interval
    from frontend.assets.design import POLL_INTERVAL
    now = time.time()
    if now - entry.get("last_poll", 0) < POLL_INTERVAL:
        return None

    try:
        state = fetch_fn()
    except Exception:
        return None
    entry["last_poll"] = now

    if not state:
        return None

    fp = _state_fingerprint(state)
    if fp == entry.get("last_hash"):
        return None  # no meaningful change — skip re-render

    entry["last_hash"] = fp
    tracker[task_id] = entry
    return state
