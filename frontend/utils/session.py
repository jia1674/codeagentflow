"""Session state initialization for CodeAgentFlow."""

import streamlit as st

from frontend.utils.polling import _SESSION_KEY as POLL_TRACKER_KEY

DEFAULTS: dict = {
    "running": False,
    "current_task_id": None,
    "run_result": None,
    "poll_error": None,
    "live_state": None,
    "_correction_submitted": False,
    "_clarify_submitted": False,
    "nav_page": "dashboard",  # stable page key (not display label)
    "use_mock": True,
    "selected_provider": "openai",
    "selected_model": "gpt-4o",
    "mock_route": "golden",
    "api_keys": {},
    # Internal timestamps & flags (P2-13: prevent stale values from developer reruns)
    "_last_state_poll_ts": 0.0,
    "_last_full_state_ts": 0.0,
    "_task_start_time": 0.0,
    "_last_ws_ts": 0.0,
    "_ws_status": "disconnected",
    "_sse_injected_for": None,
    "_correction_submitted_at_fix": -1,
    "_ws_read_ctr": 0,
    "_ws_bridge_placeholder": None,
    POLL_TRACKER_KEY: {},
    "_monitor_last_refresh": 0.0,
}


# Keys that are scoped to the current task and should be reset on task switch.
_TASK_SCOPED_KEYS: frozenset = frozenset({
    "current_task_id",
    "run_result",
    "poll_error",
    "live_state",
    "_correction_submitted",
    "_clarify_submitted",
    "_last_state_poll_ts",
    "_last_full_state_ts",
    "_task_start_time",
    "_last_ws_ts",
    "_ws_status",
    "_sse_injected_for",
    "_correction_submitted_at_fix",
    "_ws_read_ctr",
    "_ws_bridge_placeholder",
    POLL_TRACKER_KEY,
    "_monitor_last_refresh",
    "correction_input_init",
})


def init_session():
    """Ensure all default session state keys exist."""
    for k, v in DEFAULTS.items():
        if k not in st.session_state:
            st.session_state[k] = v


def reset_task_state():
    """Reset all task-scoped session keys to their defaults.

    Call this when starting a new task (create, or loading a different
    task into the monitor) so stale values from a previous run don't leak
    into the new task's context.
    """
    for key in _TASK_SCOPED_KEYS:
        if key in DEFAULTS:
            st.session_state[key] = DEFAULTS[key]
        elif key in st.session_state:
            del st.session_state[key]
