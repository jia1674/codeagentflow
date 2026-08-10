"""Extracted 3-tier auto-refresh loop (SSE → polling → staleness).

Previously duplicated identically in ``task_create.py`` and ``task_monitor.py``.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import streamlit as st

from frontend.assets.design import WS_STALE_AFTER
from frontend.utils.ws import sse_inject, sse_read, sse_stop


def run(
    task_id: str,
    fetch_fn: Callable[[], dict | None],
    *,
    state: dict | None = None,
    session_prefix: str = "",
    inject_sse: bool = True,
    on_sse_event: Callable[[dict], None] | None = None,
) -> dict | None:
    """One tick of the auto-refresh cycle. Call this in the render loop.

    Tiers (in priority order):
      1. **SSE** — inject EventSource iframe, read latest event.
      2. **Polling** — change-detection poll via ``start_polling``.
      3. **Staleness** — unconditional periodic rerun as last resort.

    Args:
        task_id: The task to watch.
        fetch_fn: Zero-arg callable that returns the latest state dict (or None).
        state: Current known state dict (used to decide terminality).
        session_prefix: Prefix for session_state keys (e.g. ``"_monitor"``).
        inject_sse: If True, inject the SSE bridge (default). Set False when SSE
                    is already handled elsewhere.
        on_sse_event: Optional callback receiving the latest SSE event dict.
                      When provided, this is called *instead of* storing to
                      ``_live_state``, allowing callers to merge SSE deltas.

    Returns:
        Updated state dict if a change was detected, or None.
    """
    # ── Terminal guard ──
    if state and (
        state.get("completed") or state.get("error") or state.get("correction_active")
    ):
        sse_stop(task_id)
        # Reset injection tracking so the SSE bridge is rebuilt when the
        # pipeline resumes (e.g. after HITL is resolved or clarification
        # auto-continues).  Without this, sse_inject() sees the same task_id
        # and skips re-injection, leaving the page polling-only.
        st.session_state._sse_injected_for = None
        return None

    # ── Tier 1: SSE ──
    if inject_sse:
        sse_inject(task_id)
        sse_data = sse_read(task_id)
        sse_events = sse_data.get("e", [])
        if sse_events:
            if on_sse_event is not None:
                on_sse_event(sse_events[-1])
            else:
                st.session_state[f"{session_prefix}_live_state"] = sse_events[-1]
            st.rerun()

    # ── Tier 2: Polling with change detection ──
    from frontend.utils.polling import start_polling

    changed = start_polling(task_id, fetch_fn)
    if changed is not None:
        st.session_state[f"{session_prefix}_live_state"] = changed
        st.rerun()

    # ── Tier 3: Periodic stall refresh ──
    last_key = f"{session_prefix}_last_refresh"
    last_refresh = st.session_state.get(last_key, 0.0)
    if time.time() - last_refresh > WS_STALE_AFTER:
        st.session_state[last_key] = time.time()
        time.sleep(0.1)  # minimal yield — non-blocking for Streamlit
        st.rerun()

    return None
