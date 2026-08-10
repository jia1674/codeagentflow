"""HTTP helpers for backend communication."""

from __future__ import annotations

import requests
import streamlit as st

from frontend.assets.design import BACKEND


@st.cache_resource
def http_session() -> requests.Session:
    """Reuse TCP connections across Streamlit reruns."""
    session = requests.Session()
    session.headers.update({"Connection": "keep-alive"})
    return session


@st.cache_data(ttl=5)
def backend_health() -> bool:
    """Check if backend is reachable.  Cached for 5 s to avoid hammering.

    Uses a 1-second timeout to minimize perceived latency when the backend
    is starting up and Streamlit hot-reloads clear the cache.
    """
    try:
        r = http_session().get(f"{BACKEND}/health", timeout=1)
        return r.status_code == 200
    except Exception:
        return False


@st.cache_data(ttl=300)
def load_model_registry() -> dict:
    """Load available LLM providers/models from backend.  Cached 5 min."""
    try:
        r = http_session().get(f"{BACKEND}/api/agent/models", timeout=5)
        if r.status_code == 200:
            body = r.json()
            # Unwrap {code, msg, data} envelope
            if isinstance(body, dict) and "code" in body and "data" in body:
                return body["data"]
            return body
    except Exception:
        pass
    return {}


def api_call(method: str, path: str, headers=None, json_body=None, timeout=None, **kwargs) -> tuple[int, dict]:
    """Make a JSON API call to the backend.  Returns (status_code, data_dict)."""
    url = f"{BACKEND}{path}"
    try:
        session = http_session()
        request_timeout = timeout or (5 if method == "GET" else 15)
        if method == "GET":
            r = session.get(url, params=kwargs, headers=headers or {}, timeout=request_timeout)
        else:
            # For non-GET methods, send kwargs as JSON body when json_body is not
            # explicitly provided.  Prevents data from leaking into URL query params.
            body = json_body if json_body is not None else (kwargs if kwargs else None)
            r = session.request(method, url, json=body, headers=headers or {}, timeout=request_timeout)
        ct = r.headers.get("content-type", "")
        if not ct.startswith("application/json"):
            return r.status_code, {}
        body = r.json()
        # Auto-unwrap {code, msg, data} envelopes so callers receive the
        # inner payload transparently — no breaking change required.
        if isinstance(body, dict) and "code" in body and "data" in body:
            return r.status_code, body["data"]
        return r.status_code, body
    except requests.ConnectionError:
        return 0, {"detail": "Cannot connect to backend"}
    except requests.Timeout:
        return 0, {"detail": "Request timed out — backend may be overloaded. Try again or check if the backend is running."}
    except Exception as e:
        return 0, {"detail": str(e)}


@st.cache_data(ttl=60, show_spinner=False)
def download_package_bytes(task_id: str, version: int = 0) -> bytes | None:
    """Fetch a package ZIP via the backend download endpoint.

    Cached for 60 s — the download button triggers a fresh read each click.
    Returns ``None`` when the backend is unreachable or the file is missing.
    """
    url = f"{BACKEND}/api/agent/download/{task_id}"
    params = {}
    if version > 0:
        params["version"] = version
    try:
        session = http_session()
        r = session.get(url, params=params, timeout=30)
        if r.status_code == 200:
            return r.content
    except Exception:
        pass
    return None


def merge_state(base: dict | None, update: dict | None) -> dict:
    """Shallow-merge state updates, keeping existing keys when update value is None."""
    merged = dict(base or {})
    for key, value in (update or {}).items():
        if value is not None:
            merged[key] = value
    return merged


def refresh_live_state(task_id: str, *, force: bool = False, full: bool = False) -> dict:
    """Refresh task state with throttling; summary endpoint for fast polling."""
    import time
    from frontend.assets.design import STATE_SUMMARY_INTERVAL

    now = time.time()
    last_poll = st.session_state.get("_last_state_poll_ts", 0.0)
    if not force and not full and now - last_poll < STATE_SUMMARY_INTERVAL:
        return st.session_state.get("live_state") or {}

    endpoint = f"/api/agent/state/{task_id}" if full else f"/api/agent/state/{task_id}/summary"
    sc, data = api_call("GET", endpoint, timeout=10 if full else 4)
    if sc == 200:
        st.session_state.live_state = merge_state(st.session_state.get("live_state"), data)
        st.session_state["_last_state_poll_ts"] = now
    else:
        st.session_state.poll_error = data.get("detail", "状态刷新失败")
    return st.session_state.get("live_state") or {}
