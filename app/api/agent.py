from __future__ import annotations

import asyncio
import logging
import os
import time

from fastapi import (
    APIRouter,
    Body,
    Depends,
    Header,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from typing import Literal

from app.api.agent_helpers import (
    inject_mock_responses,
    ok,
    serialize_correction_history,
    state_summary,
)
from app.core.deps import (
    create_orchestrator,
    get_orchestrator,
)
from app.core.event_bus import event_bus
from app.correction.planner import (
    CorrectionResumeRequest,
    build_correction_plan,
    make_resume_request,
)
from app.llm.manager import PROVIDER_REGISTRY
from app.orchestration.graph import AgentOrchestrator

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agent", tags=["Agent"])


class RunPipelineRequest(BaseModel):
    """Request body for POST /agent/run/{task_id}."""
    requirement: str
    mock: Literal["off", "golden", "fix", "hitl"] = "off"


class ResumeRequest(BaseModel):
    """Request body for POST /agent/resume/{task_id}."""
    correction_input: str = ""
    confirmed: bool = False
    fix_scope: str = "full"
    fix_type: str = ""
    target_file: str | None = None
    target_line: int | None = None
    priority: str = "medium"


class ClarifyRequest(BaseModel):
    """Request body for POST /agent/clarify/{task_id}."""
    answers: str = ""
    confirmed: bool = False

# Track in-flight background pipeline runs
_bg_tasks: dict[str, asyncio.Task] = {}
_bg_tasks_lock = asyncio.Lock()
_mock_run_lock = asyncio.Lock()  # serializes mock-provider setup for singleton LLM mgr
_PIPELINE_TIMEOUT_S = 1800  # 30 minutes max for a full pipeline run


async def cancel_all_background_tasks():
    """Cancel all in-flight background pipeline tasks — call during graceful shutdown."""
    async with _bg_tasks_lock:
        for task_id, task in list(_bg_tasks.items()):
            task.cancel()
        tasks = list(_bg_tasks.values())
        _bg_tasks.clear()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


@router.get("/models")
async def list_models():
    """Return available LLM providers and their models."""
    return ok({
        p: {
            "label": info["label"],
            "base_url": info["base_url"],
            "models": info["models"],
            "default_model": info["default_model"],
        }
        for p, info in PROVIDER_REGISTRY.items()
    })


@router.post("/run/{task_id}")
async def run_pipeline(
    task_id: str,
    payload: RunPipelineRequest,
    provider: str = Query("openai", description="LLM provider key"),
    model_name: str = Query("", description="Override default model"),
    api_key: str = Header("", alias="X-API-Key", description="API key (overrides env, sent as header)"),
    enable_harness: bool = Query(True, description="Enable harness safety gates"),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Execute the full 7-agent pipeline for a task (runs in background, poll GET /state for progress)."""
    requirement, mock = payload.requirement, payload.mock
    # P2-6: reject empty requirement at the API level
    if not requirement or not requirement.strip():
        raise HTTPException(status_code=400, detail="Requirement cannot be empty")
    # P2-2: validate provider against known providers
    mgr = orchestrator.llm
    known = mgr.list_providers() if hasattr(mgr, "list_providers") else ["openai"]
    if mock == "off" and provider not in known:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown provider '{provider}'. Available: {', '.join(known)}",
        )
    # Serialize mock-provider setup to prevent concurrent runs from
    # overwriting each other's mock on the shared singleton LLM manager.
    # Real (non-mock) runs are unaffected — the lock is only acquired for mock mode.
    if mock != "off":
        await _mock_run_lock.acquire()
    try:
        mgr.reset_fallback()

        orchestrator.reset()

        if mock != "off":
            try:
                from tests.fakes.mock_llm_provider import MockLLMProvider
            except ImportError:
                raise ImportError(
                    "Mock mode requires the tests/ package to be installed. "
                    "Run with mock='off' or ensure tests/ is on PYTHONPATH."
                )

            response_strings = inject_mock_responses(mock)
            mock_provider = MockLLMProvider.from_responses(*response_strings)
            mgr.set_mock_provider(mock_provider)
        else:
            mgr.clear_mock_provider()
            # P2-7: log warning for empty API key (non-blocking — env vars may supply it)
            if not api_key.strip():
                logger.warning(
                    f"Task {task_id}: no API key provided for provider '{provider}'; "
                    "backend will fall back to environment variables"
                )
            if api_key or model_name:
                mgr.set_dynamic_config(provider, api_key=api_key, model_name=model_name)
            elif provider != "openai":
                # Switching provider without new key — keep env-based key intact
                mgr.set_dynamic_config(provider, model_name=model_name)

        orchestrator.set_llm_manager(mgr)

        # Cancel any previous run for this task_id and wait for it to exit
        async with _bg_tasks_lock:
            old = _bg_tasks.pop(task_id, None)
        if old is not None:
            old.cancel()
            try:
                await old
            except (asyncio.CancelledError, Exception):
                pass

        # Launch pipeline in background with timeout
        async def _run_bg():
            try:
                await asyncio.wait_for(
                    orchestrator.run(task_id, requirement, mock_mode=mock, enable_harness=enable_harness),
                    timeout=_PIPELINE_TIMEOUT_S,
                )
            except asyncio.TimeoutError:
                logger.error(f"Pipeline {task_id} timed out after {_PIPELINE_TIMEOUT_S}s")
            except asyncio.CancelledError:
                logger.info(f"Pipeline {task_id} cancelled")
            except Exception as exc:
                logger.exception(f"Background pipeline {task_id} failed: {exc}")
            finally:
                if mock != "off":
                    mgr.clear_mock_provider()
                    _mock_run_lock.release()
                async with _bg_tasks_lock:
                    _bg_tasks.pop(task_id, None)

        async with _bg_tasks_lock:
            _bg_tasks[task_id] = asyncio.create_task(_run_bg())

        return ok({
            "task_id": task_id,
            "status": "running",
            "completed": False,
            "correction_active": False,
            "message": "Pipeline started. Poll GET /api/agent/state/{task_id} for progress.",
        })
    except Exception as exc:
        if mock != "off":
            _mock_run_lock.release()
        logger.exception(f"Pipeline launch failed for task {task_id}: {exc}")
        raise HTTPException(status_code=500, detail="Pipeline execution failed. Please check server logs.")


@router.post("/clarify/{task_id}")
async def clarify_pipeline(
    task_id: str,
    payload: ClarifyRequest,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    answers, confirmed = payload.answers, payload.confirmed
    """Resume a clarification-paused pipeline with user answers."""
    try:
        snapshot = orchestrator.get_state(task_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
        if not snapshot.clarification_active:
            if snapshot.completed:
                raise HTTPException(status_code=409, detail=f"Task {task_id} already completed")
            raise HTTPException(status_code=409, detail=f"Task {task_id} is not awaiting clarification (current: {snapshot.current_stage})")

        state = await orchestrator.resume_clarify(
            task_id,
            answers=answers,
            confirmed=confirmed,
        )
        return ok({
            "task_id": task_id,
            "status": "completed" if state.completed else state.current_stage,
            "clarification_active": state.clarification_active,
            "clarification_confirmed": state.clarification_confirmed,
            "completed": state.completed,
            "requirement": state.requirement,
            "node_timings": state.node_timings,
        })
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Clarify failed for task {task_id}: {exc}")
        raise HTTPException(status_code=500, detail="Clarification failed. Please check server logs.")


@router.post("/resume/{task_id}")
async def resume_pipeline(
    task_id: str,
    payload: CorrectionResumeRequest | None = Body(default=None),
    correction_input: str = Query("", description="Human correction notes / fix direction"),
    confirmed: bool = Query(False, description="True when human confirms pass, False when providing corrections"),
    fix_type: str = Query("", description="security | coverage | logic | style | performance | general"),
    fix_scope: str = Query("full", description="full | test_only | doc_only | config"),
    hitl_input: str = Query("", description="Legacy HITL input, kept for backward compat"),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Resume a correction-paused pipeline with human input."""
    try:
        request = make_resume_request(
            payload,
            correction_input=correction_input,
            confirmed=confirmed,
            fix_type=fix_type,
            fix_scope=fix_scope,
            hitl_input=hitl_input,
        )
        snapshot = orchestrator.get_state(task_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
        if not snapshot.correction_active:
            if snapshot.completed:
                raise HTTPException(status_code=409, detail=f"Task {task_id} already completed (status: {snapshot.current_stage})")
            raise HTTPException(status_code=409, detail=f"Task {task_id} is not awaiting correction (current: {snapshot.current_stage})")

        plan = build_correction_plan(snapshot, request)
        resolved_input = request.correction_input

        # If this was a mock run, restock the mock provider for the resume leg
        if snapshot.mock_mode != "off":
            from app.harness.mock_restock import _restock_mock_responses
            try:
                from tests.fakes.mock_llm_provider import MockLLMProvider
            except ImportError:
                raise ImportError(
                    "Mock mode requires the tests/ package to be installed."
                )

            resume_responses = _restock_mock_responses(
                confirmed=request.confirmed or False,
                target_node=plan.get("target_node", ""),
                fix_scope_value=request.fix_scope.value if request.fix_scope else "",
            )
            mock_provider = MockLLMProvider.from_responses(*resume_responses)
            mgr = orchestrator.llm
            mgr.set_mock_provider(mock_provider)
            orchestrator.set_llm_manager(mgr)

        state = await orchestrator.resume(
            task_id,
            resolved_input,
            request.confirmed,
            request.fix_scope.value,
            plan["fix_type"],
            target_file=request.target_file,
            target_line=request.target_line,
            priority=request.priority,
        )
        # Clear mock after resume completes to avoid polluting next run
        orchestrator.llm.clear_mock_provider()
        return ok({
            "task_id": task_id,
            "status": "completed" if state.completed else state.current_stage,
            "correction_active": state.correction_active,
            "correction_confirmed": state.correction_confirmed,
            "completed": state.completed,
            "arbitration_report": state.arbitration_report,
            "correction_plan": plan,
            "correction_history": serialize_correction_history(state),
            "node_timings": state.node_timings,
            "agent_confidences": state.agent_confidences,
            "planning_output": state.planning_output,
            "code_dev_output": state.code_dev_output,
            "unit_test_output": state.unit_test_output,
            "static_scan_output": state.static_scan_output,
            "code_review_output": state.code_review_output,
            "doc_gen_output": state.doc_gen_output,
            "delivery_self_check": state.delivery_self_check,
            "package_manifest": state.package_manifest,
            "package_verification": state.package_verification,
            "error": state.error,
            "error_info": state.error_info,
            "package_zip_path": state.package_zip_path,
            "package_version": state.package_version,
        })
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        logger.exception(f"State query failed: {exc}")
        raise HTTPException(status_code=500, detail="Failed to retrieve task state. Please check server logs.")


@router.post("/correction/preview/{task_id}")
async def preview_correction(
    task_id: str,
    payload: CorrectionResumeRequest | None = Body(default=None),
    correction_input: str = Query("", description="Human correction notes / fix direction"),
    confirmed: bool = Query(False, description="True when human confirms pass, False when providing corrections"),
    fix_type: str = Query("", description="security | coverage | logic | style | performance | general"),
    fix_scope: str = Query("full", description="full | test_only | doc_only | config"),
    hitl_input: str = Query("", description="Legacy HITL input, kept for backward compat"),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Preview correction routing before resuming the graph."""
    try:
        state = await orchestrator.get_or_recover_state(task_id)
        if state is None:
            raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
        request = make_resume_request(
            payload,
            correction_input=correction_input,
            confirmed=confirmed,
            fix_type=fix_type,
            fix_scope=fix_scope,
            hitl_input=hitl_input,
        )
        return ok({
            "task_id": task_id,
            "correction_active": state.correction_active,
            "current_stage": state.current_stage,
            "plan": build_correction_plan(state, request),
        })
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/state/{task_id}")
async def get_task_state(
    task_id: str,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Get current pipeline state for a task (includes checkpoint)."""
    state = await orchestrator.get_or_recover_state(task_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"No state found for task {task_id}")
    return ok({
        "task_id": state.task_id,
        "requirement": state.requirement,
        "current_stage": state.current_stage,
        "completed": state.completed,
        "clarification_active": state.clarification_active,
        "clarification_questions": state.clarification_questions,
        "correction_active": state.correction_active,
        "hitl_active": state.hitl_active,
        "fix_count": state.fix_count,
        "agent_confidences": state.agent_confidences,
        "arbitration_report": state.arbitration_report,
        "correction_history": serialize_correction_history(state),
        "node_timings": state.node_timings,
        "token_usage": state.token_usage,
        "planning_output": state.planning_output,
        "code_dev_output": state.code_dev_output,
        "unit_test_output": state.unit_test_output,
        "test_results": state.test_results,
        "static_scan_output": state.static_scan_output,
        "code_review_output": state.code_review_output,
        "doc_gen_output": state.doc_gen_output,
        "delivery_self_check": state.delivery_self_check,
        "package_manifest": state.package_manifest,
        "package_verification": state.package_verification,
        "error": state.error,
        "error_info": state.error_info,
        "package_zip_path": state.package_zip_path,
        "package_version": state.package_version,
    })


@router.get("/state/{task_id}/summary")
async def get_taskstate_summary(
    task_id: str,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Get a compact task state for high-frequency UI polling."""
    state = await orchestrator.get_or_recover_state(task_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"No state found for task {task_id}")
    return ok(state_summary(state))


@router.get("/trust-scores")
async def get_trust_scores(
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Get current trust scores for all agents."""
    scores = getattr(orchestrator, "trust_scores", None) or {}
    return ok({
        role: {
            "recent_success_rate": ts.recent_success_rate,
            "total_executions": ts.total_executions,
            "decay_factor": ts.decay_factor,
            "effective_trust": ts.effective_trust(),
        }
        for role, ts in scores.items()
    })


@router.get("/package/{task_id}/versions")
async def list_package_versions(task_id: str):
    """List all versioned packages for a task."""
    import glob as glob_mod
    export_dir = os.path.join(os.getcwd(), "exports")
    pattern = os.path.join(export_dir, f"{task_id}_v*.zip")
    files = glob_mod.glob(pattern)
    versions = []
    for f in sorted(files):
        basename = os.path.basename(f).replace(".zip", "")
        v_str = basename.replace(f"{task_id}_v", "")
        try:
            v = int(v_str)
        except ValueError:
            continue
        stat = os.stat(f)
        versions.append({
            "version": v,
            "filename": os.path.basename(f),
            "size_bytes": stat.st_size,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_ctime)),
        })
    return ok({"task_id": task_id, "versions": versions})


@router.get("/download/{task_id}")
async def download_package(task_id: str, version: int = Query(0, description="Specific version, 0 = latest")):
    """Download the packaged zip archive for a completed task."""
    # Prevent path traversal — only allow safe characters
    import re
    if not re.match(r'^[a-zA-Z0-9_-]+$', task_id):
        raise HTTPException(status_code=400, detail="Invalid task ID format")
    safe_tid = os.path.basename(task_id)
    if version > 0:
        zip_path = os.path.join(os.getcwd(), "exports", f"{safe_tid}_v{version}.zip")
    else:
        zip_path = os.path.join(os.getcwd(), "exports", f"{safe_tid}.zip")
    if not os.path.isfile(zip_path):
        raise HTTPException(status_code=404, detail=f"No package found for task {task_id} v{version}")
    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=f"{task_id}_v{version}.zip" if version > 0 else f"{task_id}.zip",
        headers={"Content-Disposition": f'attachment; filename="{os.path.basename(zip_path)}"'},
    )


@router.get("/stream/{task_id}")
async def sse_stream(
    task_id: str,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Server-Sent Events endpoint — real-time token-level streaming.

    Subscribes to the EventBus for this task and forwards events as SSE.
    Sends an initial snapshot so clients can initialise before the first event.
    Keeps the connection alive with periodic comments (keepalive).
    """
    import json as _json

    async def event_generator():
        q = await event_bus.subscribe(task_id)
        try:
            # Initial snapshot
            current = await orchestrator.get_or_recover_state(task_id)
            if current:
                snapshot = state_summary(current)
                snapshot_event = snapshot.pop("event", "snapshot")
                yield f"event: {snapshot_event}\ndata: {_json.dumps(snapshot, ensure_ascii=False)}\n\n"

            t0 = time.time()
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=30)
                    # Emit standard SSE "event:" field so HTMX sse extension
                    # can trigger hx-trigger="sse:node_completed" listeners.
                    event_name = event.pop("event", "message")
                    yield f"event: {event_name}\ndata: {_json.dumps(event, ensure_ascii=False)}\n\n"
                    if event.get("completed"):
                        break
                    if time.time() - t0 > _PIPELINE_TIMEOUT_S:
                        yield f"data: {_json.dumps({'event': 'timeout', 'msg': 'SSE stream max duration reached'}, ensure_ascii=False)}\n\n"
                        break
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            await event_bus.unsubscribe(task_id, q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.websocket("/ws/{task_id}")
async def ws_task(task_id: str, websocket: WebSocket):
    """Real-time pipeline event stream via WebSocket.

    Pushes node_completed events as the pipeline executes.  On connect, sends
    a snapshot of the current task state so the client can initialise before
    the next event arrives.
    """
    await websocket.accept()
    q = await event_bus.subscribe(task_id)
    try:
        orchestrator = get_orchestrator()
        current = await orchestrator.get_or_recover_state(task_id)
        if current:
            await websocket.send_json({
                "event": "snapshot",
                "current_stage": current.current_stage,
                "node_timings": current.node_timings,
                "correction_active": current.correction_active,
                "completed": current.completed,
                "test_results": current.test_results,
                "error": current.error,
            })
        while True:
            try:
                event = await asyncio.wait_for(q.get(), timeout=30)
                await websocket.send_json(event)
            except asyncio.TimeoutError:
                # Keepalive — no events, connection still alive
                await websocket.send_json({"event": "keepalive"})
            except WebSocketDisconnect:
                break
    except WebSocketDisconnect:
        pass
    finally:
        await event_bus.unsubscribe(task_id, q)
