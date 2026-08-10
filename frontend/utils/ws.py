"""Streaming helpers — SSE EventSource bridge for Streamlit.

Replaces the previous WebSocket + sessionStorage bridge with a simpler
Server-Sent Events (EventSource) listener that feeds into the same
sessionStorage channel that ws_read() consumes.
"""

from __future__ import annotations

import json

import streamlit as st
import streamlit.components.v1 as components

from frontend.assets.design import BACKEND


def sse_target(task_id: str) -> str:
    """SSE endpoint URL for a task."""
    return f"{BACKEND}/api/agent/stream/{task_id}"


def sse_inject(task_id: str):
    """Inject a persistent EventSource listener via iframe.

    SSE events are accumulated into ``sessionStorage._cf_sse_ev`` and
    consumed by :func:`sse_read` on the next rerun — identical contract
    to the old WebSocket bridge but using standard SSE.

    Only (re)injects when the task_id changes, to avoid accumulating
    invisible iframes in the DOM.

    Includes exponential-backoff reconnection (1s → 2s → 4s → ... max 30s)
    so transient network blips or server restarts don't permanently break
    the event stream.
    """
    # P3-4: validate task_id before injecting
    if not task_id or not task_id.strip():
        return
    last_tid = st.session_state.get("_sse_injected_for")
    if last_tid == task_id:
        return  # already injected for this task
    st.session_state["_sse_injected_for"] = task_id
    url = sse_target(task_id)
    # Use task-scoped sessionStorage keys to prevent cross-tab event mixing (P1-10)
    storage_key_ev = f"_cf_sse_ev_{task_id}"
    storage_key_ts = f"_cf_sse_ts_{task_id}"
    storage_key_status = f"_cf_sse_status_{task_id}"
    storage_key_stop = f"_cf_sse_stop_{task_id}"
    components.html(f"""
    <script>
    (function() {{
        var STORAGE_EV = '{storage_key_ev}';
        var STORAGE_TS = '{storage_key_ts}';
        var STORAGE_STATUS = '{storage_key_status}';
        var STORAGE_STOP = '{storage_key_stop}';
        var RECONNECT_BASE_MS = 1000;
        var RECONNECT_MAX_MS = 30000;
        var IDLE_CHECK_MS = 5000;
        var reconnectDelay = RECONNECT_BASE_MS;
        var src = null;
        var idleTimer = null;

        function stopAndCleanup() {{
            if (idleTimer) {{ clearInterval(idleTimer); idleTimer = null; }}
            if (src) {{ try {{ src.close(); }} catch(e) {{}} src = null; }}
            sessionStorage.setItem(STORAGE_STATUS, 'stopped');
            sessionStorage.removeItem(STORAGE_STOP);
        }}

        function checkIdle() {{
            if (sessionStorage.getItem(STORAGE_STOP) === '1') {{
                stopAndCleanup();
            }}
        }}

        function connect() {{
            // Don't reconnect if we've been signalled to stop
            if (sessionStorage.getItem(STORAGE_STOP) === '1') {{
                stopAndCleanup();
                return;
            }}
            if (src) {{
                try {{ src.close(); }} catch(e) {{}}
            }}
            src = new EventSource('{url}');
            src.onopen = function() {{
                sessionStorage.setItem(STORAGE_STATUS, 'connected');
                reconnectDelay = RECONNECT_BASE_MS;  // reset on success
            }};
            src.onmessage = function(e) {{
                // Check stop flag on every message
                if (sessionStorage.getItem(STORAGE_STOP) === '1') {{
                    stopAndCleanup();
                    return;
                }}
                try {{
                    var events = JSON.parse(sessionStorage.getItem(STORAGE_EV) || '[]');
                    events.push(JSON.parse(e.data));
                    // P2-8: sort by timestamp to maintain causal order across parallel nodes
                    events.sort(function(a, b) {{ return (a.timestamp || 0) - (b.timestamp || 0); }});
                    if (events.length > 20) events = events.slice(-20);
                    var payload = JSON.stringify(events);
                    // Guard against sessionStorage quota overflow (P2-12):
                    // keep events under ~100KB by trimming to last 5 on write failure
                    try {{
                        sessionStorage.setItem(STORAGE_EV, payload);
                    }} catch (quotaErr) {{
                        events = events.slice(-5);
                        sessionStorage.setItem(STORAGE_EV, JSON.stringify(events));
                    }}
                    sessionStorage.setItem(STORAGE_TS, Date.now().toString());
                }} catch(err) {{}}
            }};
            src.onerror = function() {{
                // Don't reconnect if stopped
                if (sessionStorage.getItem(STORAGE_STOP) === '1') {{
                    stopAndCleanup();
                    return;
                }}
                sessionStorage.setItem(STORAGE_STATUS, 'reconnecting');
                try {{ src.close(); }} catch(e) {{}}
                src = null;
                // Exponential backoff: 1s → 2s → 4s → 8s → 16s → 30s (capped)
                setTimeout(connect, reconnectDelay);
                reconnectDelay = Math.min(reconnectDelay * 2, RECONNECT_MAX_MS);
            }};
        }}

        // Start idle guard timer
        idleTimer = setInterval(checkIdle, IDLE_CHECK_MS);
        connect();
    }})();
    </script>
    """, height=0)


def sse_read(task_id: str = "") -> dict:
    """Read accumulated SSE events from sessionStorage.

    Returns ``{"e": [...], "t": timestamp, "s": status}``.
    Same interface as the old ``ws_read()``.

    Uses a stable container to replace the iframe on each call instead
    of accumulating invisible iframes in the DOM.

    When *task_id* is provided, uses task-scoped sessionStorage keys to
    prevent event cross-contamination across browser tabs (P1-10).
    """
    ctr = st.session_state.get("_ws_read_ctr", 0)
    st.session_state["_ws_read_ctr"] = ctr + 1
    # Fall back to legacy global keys when no task_id is given
    ev_key = f"_cf_sse_ev_{task_id}" if task_id else "_cf_sse_ev"
    ts_key = f"_cf_sse_ts_{task_id}" if task_id else "_cf_sse_ts"
    status_key = f"_cf_sse_status_{task_id}" if task_id else "_cf_sse_status"
    html = f"""
    <script>
    var events = sessionStorage.getItem('{ev_key}') || '[]';
    var ts = sessionStorage.getItem('{ts_key}') || '0';
    var status = sessionStorage.getItem('{status_key}') || 'disconnected';
    sessionStorage.setItem('{ev_key}', '[]');
    var out = JSON.stringify({{e: JSON.parse(events), t: parseInt(ts), s: status}});
    window.parent.postMessage({{isStreamlitMessage: true, type: 'streamlit:setComponentValue', value: out}}, '*');
    </script>
    """
    # Replace previous iframe to prevent DOM accumulation
    placeholder = st.session_state.get("_ws_bridge_placeholder")
    if placeholder is None:
        placeholder = st.empty()
        st.session_state["_ws_bridge_placeholder"] = placeholder
    with placeholder:
        raw = components.html(html, height=0)
    try:
        return json.loads(raw) if raw and isinstance(raw, str) else {"e": [], "t": 0, "s": "disconnected"}
    except Exception:
        return {"e": [], "t": 0, "s": "disconnected"}


# Keep backward-compatible aliases
ws_inject = sse_inject
ws_read = sse_read


def sse_stop(task_id: str = ""):
    """Signal the SSE EventSource to disconnect and stop reconnect attempts.

    Call this when a task reaches a terminal state (completed, error) or is
    paused/correcting — the EventSource will close itself on the next idle
    check tick (~5 s) and won't reconnect.
    """
    stop_key = f"_cf_sse_stop_{task_id}" if task_id else "_cf_sse_stop"
    # Reuse placeholder to avoid DOM iframe accumulation
    placeholder = st.session_state.get("_ws_stop_placeholder")
    if placeholder is None:
        placeholder = st.empty()
        st.session_state["_ws_stop_placeholder"] = placeholder
    with placeholder:
        components.html(f"""
        <script>
        sessionStorage.setItem('{stop_key}', '1');
        </script>
        """, height=0)


def sse_clear(task_id: str = ""):
    """Clear all accumulated SSE events from sessionStorage.

    Call this when transitioning out of a paused state (HITL, clarification)
    to prevent stale events from overwriting fresh live state.

    When *task_id* is provided, clears task-scoped keys only.
    """
    # F12: also reset the Python-side live_state to prevent stale merge
    st.session_state.live_state = None
    # Also reset SSE injection tracking so the next ws_inject creates a fresh connection
    st.session_state._sse_injected_for = None
    ev_key = f"_cf_sse_ev_{task_id}" if task_id else "_cf_sse_ev"
    # Also clear the stop flag when clearing events, so a restarted task
    # doesn't find a stale stop signal.
    stop_key = f"_cf_sse_stop_{task_id}" if task_id else "_cf_sse_stop"
    # Reuse placeholder to avoid DOM iframe accumulation
    placeholder = st.session_state.get("_ws_clear_placeholder")
    if placeholder is None:
        placeholder = st.empty()
        st.session_state["_ws_clear_placeholder"] = placeholder
    with placeholder:
        components.html(f"""
        <script>
        sessionStorage.setItem('{ev_key}', '[]');
        sessionStorage.removeItem('{stop_key}');
        </script>
        """, height=0)
