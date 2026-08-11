"""Frontend page routes — server-rendered Jinja2 templates with HTMX fragment endpoints.

All ``/api/*`` endpoints remain unchanged. These routes serve HTML pages and
HTMX partials, fetching data from the existing API layer internally.

Uses httpx.ASGITransport to call the API in-process (no TCP) when the app
reference has been set via ``init_app()``. Falls back to HTTP if not configured.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(include_in_schema=False)

# ── API client (in-process ASGITransport when app is wired, HTTP fallback) ──

_client: httpx.AsyncClient | None = None
_app_ref = None  # set by init_app() from main.py; avoids circular import
BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")


def init_app(app) -> None:
    """Wire the FastAPI app for in-process API calls via ASGITransport.

    Called from ``app/main.py`` after the app is created.  Once wired all
    internal ``_api()`` calls bypass TCP entirely.
    """
    global _app_ref
    _app_ref = app


async def _get_client() -> httpx.AsyncClient:
    """Return (and lazily create) the shared httpx client.

    Prefers in-process ASGITransport when the app has been wired, falling back
    to HTTP against ``BACKEND_URL`` otherwise.
    """
    global _client
    if _client is not None:
        return _client

    if _app_ref is not None:
        transport = httpx.ASGITransport(app=_app_ref)  # type: ignore[arg-type]
        _client = httpx.AsyncClient(
            transport=transport,
            base_url="http://_asgi/",
            timeout=httpx.Timeout(15.0),
        )
        logger.info("Frontend API client using in-process ASGITransport")
    else:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(15.0))
        logger.info("Frontend API client using HTTP (BACKEND_URL=%s)", BACKEND_URL)
    return _client


async def close_client() -> None:
    """Close the shared httpx client (called at app shutdown)."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


# ── helpers ──────────────────────────────────────────────────────────


async def _api(method: str, path: str, **kwargs) -> tuple[int, dict | None]:
    """Call our own /api endpoints internally. Returns (status_code, data)."""
    client = await _get_client()

    # Separate headers from body/params kwargs
    extra_headers = kwargs.pop("_headers", None) or {}

    try:
        url = f"{BACKEND_URL}{path}" if _app_ref is None else path
        method_upper = method.upper()
        if method_upper == "GET":
            resp = await client.get(url, params=kwargs, headers=extra_headers)
        elif method_upper == "POST":
            resp = await client.post(url, json=kwargs, headers=extra_headers)
        elif method_upper == "PUT":
            resp = await client.put(url, json=kwargs, headers=extra_headers)
        elif method_upper == "DELETE":
            resp = await client.delete(url, params=kwargs, headers=extra_headers)
        else:
            logger.error("Unsupported HTTP method: %s", method_upper)
            return 0, None
        body = resp.json()
        # Unwrap {code, msg, data} envelope
        data = body.get("data") if isinstance(body, dict) else body
        return resp.status_code, data
    except httpx.TimeoutException:
        logger.error("API call timeout: %s %s", method.upper(), path)
        return 0, None
    except httpx.ConnectError:
        logger.error("API call connect failed: %s %s (is the backend running?)", method.upper(), path)
        return 0, None
    except Exception:
        logger.exception("API call failed: %s %s", method.upper(), path)
        return 0, None


async def _fetch_state(task_id: str) -> dict:
    """Fetch full pipeline state for a task."""
    sc, data = await _api("GET", f"/api/agent/state/{task_id}")
    return data if sc == 200 and isinstance(data, dict) else {}


async def _fetch_trust_scores() -> dict:
    """Fetch agent trust scores."""
    sc, data = await _api("GET", "/api/agent/trust-scores")
    return data if sc == 200 and isinstance(data, dict) else {}


async def _fetch_recent_tasks(limit: int = 50) -> list:
    """Fetch recent tasks list.

    ``/api/task/recent`` returns ``{code, msg, data: [...]}`` — _api
    unwraps the envelope so ``data`` here is already the raw list.
    """
    sc, data = await _api("GET", "/api/task/recent", limit=limit)
    if sc == 200 and isinstance(data, list):
        return data
    return []


async def _fetch_model_registry() -> dict:
    """Fetch available LLM models."""
    sc, data = await _api("GET", "/api/agent/models")
    return data if sc == 200 and isinstance(data, dict) else {}


# ── page routes ──────────────────────────────────────────────────────


@router.get("/", response_class=HTMLResponse)
async def root():
    """Redirect / to /dashboard."""
    return RedirectResponse(url="/dashboard", status_code=302)


@router.get("/dashboard", response_class=HTMLResponse)
async def page_dashboard(request: Request):
    """Dashboard landing page — KPIs, recent tasks, trust preview."""
    tasks_data = await _fetch_recent_tasks(50)
    trust_data = await _fetch_trust_scores()

    return templates.TemplateResponse(request, "pages/dashboard.html", {
        "tasks_data": tasks_data,
        "trust_data": trust_data,
    })


@router.get("/tasks/create", response_class=HTMLResponse)
async def page_task_create(request: Request):
    """Task creation form page."""
    model_registry = await _fetch_model_registry()

    return templates.TemplateResponse(request, "pages/task_create.html", {
        "model_registry": model_registry,
    })


@router.get("/tasks", response_class=HTMLResponse)
async def page_task_monitor_root(request: Request, task_id: str = ""):
    """Task monitor page (without specific task)."""
    state = {}
    if task_id:
        state = await _fetch_state(task_id)

    return templates.TemplateResponse(request, "pages/task_monitor.html", {
        "state": state,
        "task_id": task_id,
    })


@router.get("/tasks/{task_id}", response_class=HTMLResponse)
async def page_task_monitor(request: Request, task_id: str):
    """Task monitor page for a specific task."""
    state = await _fetch_state(task_id)

    return templates.TemplateResponse(request, "pages/task_monitor.html", {
        "state": state,
        "task_id": task_id,
    })


@router.get("/delivery", response_class=HTMLResponse)
async def page_delivery_view(request: Request, task_id: str = ""):
    """Delivery view page."""
    state = {}
    if task_id:
        state = await _fetch_state(task_id)

    return templates.TemplateResponse(request, "pages/delivery_view.html", {
        "state": state,
        "task_id": task_id,
    })


@router.get("/trust", response_class=HTMLResponse)
async def page_trust_dashboard(request: Request):
    """Trust dashboard page."""
    trust_data = await _fetch_trust_scores()

    return templates.TemplateResponse(request, "pages/trust.html", {
        "trust_data": trust_data,
    })


# ── Task run endpoint (proxies the API and returns live_panel HTML) ──


@router.post("/tasks/run", response_class=HTMLResponse)
async def action_task_run(request: Request):
    """Handle task creation form submission. Calls the API and returns the live
    monitoring panel HTML fragment."""
    # Parse form data
    form = await request.form()
    requirement = (form.get("requirement", "") or "").strip()
    task_id = (form.get("task_id", "") or "").strip()
    provider = (form.get("provider", "") or "").strip() or "openai"
    model_name = (form.get("model", "") or "").strip() or "gpt-4o"
    mock = (form.get("mock", "") or "").strip() or "off"
    api_key = (form.get("api_key", "") or "").strip()

    if not requirement:
        return HTMLResponse(
            content='<div class="bg-red-50 border border-red-200 rounded-lg p-4 text-red-700">❌ 请输入需求描述</div>',
            status_code=400,
        )

    if not task_id:
        from datetime import datetime

        task_id = f"demo_{datetime.now().strftime('%H%M%S')}"

    # Build API call
    body = {"requirement": requirement, "mock": mock}
    extra_headers = {}
    if provider:
        body["provider"] = provider
    if model_name:
        body["model_name"] = model_name
    if api_key:
        extra_headers["X-API-Key"] = api_key

    sc, data = await _api("POST", f"/api/agent/run/{task_id}", _headers=extra_headers, **body)

    if sc == 200 and isinstance(data, dict):
        state = await _fetch_state(task_id)
        if not state:
            state = {"task_id": task_id, "current_stage": "clarify", "requirement": requirement}

        return templates.TemplateResponse(request, "partials/live_panel.html", {
            "state": state,
            "task_id": task_id,
        })
    else:
        error_msg = data.get("msg", "未知错误") if isinstance(data, dict) else "启动失败"
        return HTMLResponse(
            content=f'<div class="bg-red-50 border border-red-200 rounded-lg p-4 text-red-700">❌ 启动失败：{error_msg}</div>',
            status_code=500,
        )


# ── HTMX fragment endpoints ──────────────────────────────────────────


@router.get("/dashboard/kpi-fragment", response_class=HTMLResponse)
async def fragment_dashboard_kpi(request: Request):
    """HTMX fragment: dashboard KPI row + recent tasks table."""
    tasks_data = await _fetch_recent_tasks(50)
    trust_data = await _fetch_trust_scores()

    return templates.TemplateResponse(request, "partials/dashboard_content.html", {
        "tasks_data": tasks_data,
        "trust_data": trust_data,
    })


@router.get("/trust/fragment", response_class=HTMLResponse)
async def fragment_trust(request: Request):
    """HTMX fragment: trust dashboard data area."""
    trust_data = await _fetch_trust_scores()

    return templates.TemplateResponse(request, "partials/trust_content.html", {
        "trust_data": trust_data,
    })


@router.get("/tasks/{task_id}/monitor-panel", response_class=HTMLResponse)
async def fragment_monitor_panel(request: Request, task_id: str):
    """HTMX fragment: full monitor panel for a task."""
    state = await _fetch_state(task_id)

    return templates.TemplateResponse(request, "partials/monitor_panel.html", {
        "state": state,
        "task_id": task_id,
    })


@router.get("/tasks/{task_id}/live-panel", response_class=HTMLResponse)
async def fragment_live_panel(request: Request, task_id: str):
    """HTMX fragment: live monitoring panel returned after task submission."""
    state = await _fetch_state(task_id)

    return templates.TemplateResponse(request, "partials/live_panel.html", {
        "state": state,
        "task_id": task_id,
    })


@router.get("/tasks/{task_id}/dag-fragment", response_class=HTMLResponse)
async def fragment_dag(request: Request, task_id: str):
    """HTMX fragment: DAG visualization only."""
    state = await _fetch_state(task_id)

    return templates.TemplateResponse(request, "partials/_dag_fragment.html", {
        "state": state,
        "task_id": task_id,
    })


@router.get("/tasks/{task_id}/stats-fragment", response_class=HTMLResponse)
async def fragment_stats(request: Request, task_id: str):
    """HTMX fragment: stat cards only."""
    state = await _fetch_state(task_id)

    return templates.TemplateResponse(request, "partials/_stats_fragment.html", {
        "state": state,
        "task_id": task_id,
    })


@router.get("/tasks/{task_id}/hitl-fragment", response_class=HTMLResponse)
async def fragment_hitl(request: Request, task_id: str):
    """HTMX fragment: HITL/clarify panel (or empty if not active)."""
    state = await _fetch_state(task_id)

    return templates.TemplateResponse(request, "partials/_hitl_fragment.html", {
        "state": state,
        "task_id": task_id,
    })


@router.get("/tasks/{task_id}/delivery-panel", response_class=HTMLResponse)
async def fragment_delivery_panel(request: Request, task_id: str):
    """HTMX fragment: delivery/artifact view panel."""
    state = await _fetch_state(task_id)

    return templates.TemplateResponse(request, "partials/delivery_panel.html", {
        "state": state,
        "task_id": task_id,
    })


@router.get("/health-fragment", response_class=HTMLResponse)
async def fragment_health(request: Request):
    """HTMX fragment: lightweight health indicator (sidebar polls this)."""
    return HTMLResponse(
        '<span class="flex items-center gap-1.5">'
        '<span class="w-2 h-2 rounded-full bg-emerald-500 inline-block"></span>'
        '<span class="text-gray-600 dark:text-gray-300">在线</span>'
        '</span>'
    )
