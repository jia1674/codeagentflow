from __future__ import annotations

import asyncio
import logging
import os
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from app.core.deps import (
    get_agent_registry,
    get_context_manager,
    get_llm_manager,
    get_observation_logger,
    get_orchestrator,
)
from app.core.event_bus import event_bus
from app.llm.manager import PROVIDER_REGISTRY
from app.orchestration.graph import AgentOrchestrator
from app.orchestration.state import CorrectionRecord

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agent", tags=["Agent"])

# Track in-flight background pipeline runs
_bg_tasks: dict[str, asyncio.Task] = {}


@router.get("/models")
async def list_models():
    """Return available LLM providers and their models."""
    return {
        p: {
            "label": info["label"],
            "base_url": info["base_url"],
            "models": info["models"],
            "default_model": info["default_model"],
        }
        for p, info in PROVIDER_REGISTRY.items()
    }


def _inject_mock_responses(mock_mode: str) -> list:
    """Build a pre-scripted response queue for demo mode."""
    from tests.fakes.agent_responses import (
        planning_pass, code_dev_pass_t1, code_dev_pass_t2,
        code_dev_pass_t3, code_dev_pass_t4,
        unit_test_pass, static_scan_clean, static_scan_vulns,
        code_review_pass, code_review_must_fix,
        unit_test_low_coverage, doc_gen_pass,
    )

    cd = [code_dev_pass_t1, code_dev_pass_t2, code_dev_pass_t3, code_dev_pass_t4]

    if mock_mode == "hitl":
        return [
            planning_pass(), *(f() for f in cd),
            unit_test_low_coverage(), static_scan_vulns(), code_review_must_fix(),
            '{"conflicts": [], "total_severity": 0.75, "level": "heavy", "next_action": "hitl", "confidence": 0.9}',
        ]
    if mock_mode == "fix":
        # Parallel static_scan || code_review — use same issue-heavy response for both
        scan_or_review_vulns = static_scan_vulns()
        return [
            planning_pass(), *(f() for f in cd),
            unit_test_pass(), scan_or_review_vulns, scan_or_review_vulns,
            '{"conflicts": [{"type": "high_severity_vuln", "severity": 0.7, "involved_roles": ["static_scan_agent"], "detail": "多个critical安全漏洞"}], "total_severity": 0.45, "level": "mild", "next_action": "fix_once", "confidence": 0.8}',
        ]
    # Default: golden path
    return [
        planning_pass(), *(f() for f in cd),
        unit_test_pass(), static_scan_clean(), code_review_pass(),
        '{"conflicts": [], "total_severity": 0.0, "level": "pass", "next_action": "pass", "confidence": 0.9}',
    ]


@router.post("/run/{task_id}")
async def run_pipeline(
    task_id: str,
    requirement: str,
    mock: str = Query("off", description="Mock mode: off | golden | fix | hitl"),
    provider: str = Query("openai", description="LLM provider key"),
    model_name: str = Query("", description="Override default model"),
    api_key: str = Header("", alias="X-API-Key", description="API key (overrides env, sent as header)"),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Execute the full 7-agent pipeline for a task (runs in background, poll GET /state for progress)."""
    try:
        from app.llm.manager import LLMManager
        mgr = LLMManager.get_instance()
        mgr.reset_fallback()

        orchestrator.reset()

        if mock != "off":
            from tests.fakes.mock_llm_provider import MockLLMProvider

            response_strings = _inject_mock_responses(mock)
            mock_provider = MockLLMProvider.from_responses(*response_strings)
            mgr.set_mock_provider(mock_provider)
        else:
            mgr.clear_mock_provider()
            if api_key or model_name or provider != "openai":
                mgr.set_dynamic_config(provider, api_key=api_key, model_name=model_name)

        # Wire LLM manager to all agents
        orchestrator.llm = mgr
        orchestrator.planning.llm = mgr
        orchestrator.code_dev.llm = mgr
        orchestrator.unit_test.llm = mgr
        orchestrator.static_scan.llm = mgr
        orchestrator.code_review.llm = mgr
        orchestrator.doc_gen.llm = mgr
        orchestrator.arbitration.llm = mgr

        # Cancel any previous run for this task_id
        if task_id in _bg_tasks:
            _bg_tasks[task_id].cancel()
            del _bg_tasks[task_id]

        # Launch pipeline in background
        async def _run_bg():
            try:
                await orchestrator.run(task_id, requirement, mock_mode=mock)
            except Exception as exc:
                logger.exception(f"Background pipeline {task_id} failed: {exc}")
            finally:
                if mock != "off":
                    mgr.clear_mock_provider()
                _bg_tasks.pop(task_id, None)

        _bg_tasks[task_id] = asyncio.create_task(_run_bg())

        return {
            "task_id": task_id,
            "status": "running",
            "completed": False,
            "correction_active": False,
            "message": "Pipeline started. Poll GET /api/agent/state/{task_id} for progress.",
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/resume/{task_id}")
async def resume_pipeline(
    task_id: str,
    correction_input: str = Query("", description="Human correction notes / fix direction"),
    confirmed: bool = Query(False, description="True when human confirms pass, False when providing corrections"),
    fix_scope: str = Query("full", description="full | test_only | doc_only | config"),
    hitl_input: str = Query("", description="Legacy HITL input, kept for backward compat"),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Resume a correction-paused pipeline with human input."""
    try:
        snapshot = orchestrator.get_state(task_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
        if not snapshot.correction_active:
            if snapshot.completed:
                raise HTTPException(status_code=409, detail=f"Task {task_id} already completed (status: {snapshot.current_stage})")
            raise HTTPException(status_code=409, detail=f"Task {task_id} is not awaiting correction (current: {snapshot.current_stage})")

        # Resolve correction input (new field takes priority, fall back to legacy hitl_input)
        resolved_input = correction_input or hitl_input

        # If this was a mock run, restock the mock provider for the resume leg
        if snapshot.mock_mode != "off":
            from tests.fakes.mock_llm_provider import MockLLMProvider
            from tests.fakes.agent_responses import (
                unit_test_pass, static_scan_clean, code_review_pass, doc_gen_pass,
            )
            if confirmed or fix_scope in ("doc_only", "config"):
                # Confirming pass / doc-only / config → doc_gen LLM call
                resume_responses = [
                    doc_gen_pass(),
                ]
            elif fix_scope in ("test_only", "targeted"):
                # Targeted / test-only: unit_test → scan → review → arbitration
                resume_responses = [
                    unit_test_pass(),
                    static_scan_clean(),
                    code_review_pass(),
                    '{"conflicts": [], "total_severity": 0.0, "level": "pass", "next_action": "pass", "confidence": 0.9}',
                ]
            else:
                # Full correction → unit_test → static_scan → code_review → arbitration(pass)
                resume_responses = [
                    unit_test_pass(), static_scan_clean(),
                    code_review_pass(),
                    '{"conflicts": [], "total_severity": 0.0, "level": "pass", "next_action": "pass", "confidence": 0.9}',
                ]

            mock_provider = MockLLMProvider.from_responses(*resume_responses)
            from app.llm.manager import LLMManager
            mgr = LLMManager.get_instance()
            mgr.set_mock_provider(mock_provider)
            orchestrator.llm = mgr
            orchestrator.planning.llm = mgr
            orchestrator.code_dev.llm = mgr
            orchestrator.unit_test.llm = mgr
            orchestrator.static_scan.llm = mgr
            orchestrator.code_review.llm = mgr
            orchestrator.doc_gen.llm = mgr
            orchestrator.arbitration.llm = mgr

        state = await orchestrator.resume(task_id, resolved_input, confirmed, fix_scope)
        # Clear mock after resume completes to avoid polluting next run
        from app.llm.manager import LLMManager
        LLMManager.get_instance().clear_mock_provider()
        return {
            "task_id": task_id,
            "status": "completed" if state.completed else state.current_stage,
            "correction_active": state.correction_active,
            "correction_confirmed": state.correction_confirmed,
            "completed": state.completed,
            "arbitration_report": state.arbitration_report,
            "correction_history": [r.model_dump() if isinstance(r, CorrectionRecord) else r for r in state.correction_history],
            "node_timings": state.node_timings,
            "agent_confidences": state.agent_confidences,
            "planning_output": state.planning_output,
            "code_dev_output": state.code_dev_output,
            "unit_test_output": state.unit_test_output,
            "static_scan_output": state.static_scan_output,
            "code_review_output": state.code_review_output,
            "doc_gen_output": state.doc_gen_output,
            "error": state.error,
            "error_info": state.error_info,
            "package_zip_path": state.package_zip_path,
            "package_version": state.package_version,
        }
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/state/{task_id}")
async def get_task_state(
    task_id: str,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Get current pipeline state for a task (includes checkpoint)."""
    state = orchestrator.get_state(task_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"No state found for task {task_id}")
    return {
        "task_id": state.task_id,
        "requirement": state.requirement,
        "current_stage": state.current_stage,
        "completed": state.completed,
        "correction_active": state.correction_active,
        "hitl_active": state.hitl_active,
        "fix_count": state.fix_count,
        "agent_confidences": state.agent_confidences,
        "arbitration_report": state.arbitration_report,
        "node_timings": state.node_timings,
        "token_usage": state.token_usage,
        "planning_output": state.planning_output,
        "code_dev_output": state.code_dev_output,
        "unit_test_output": state.unit_test_output,
        "test_results": state.test_results,
        "static_scan_output": state.static_scan_output,
        "code_review_output": state.code_review_output,
        "doc_gen_output": state.doc_gen_output,
        "error": state.error,
        "error_info": state.error_info,
        "package_zip_path": state.package_zip_path,
        "package_version": state.package_version,
    }


@router.get("/trust-scores")
async def get_trust_scores(
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
):
    """Get current trust scores for all agents."""
    return {
        role: {
            "recent_success_rate": ts.recent_success_rate,
            "total_executions": ts.total_executions,
            "decay_factor": ts.decay_factor,
            "effective_trust": ts.effective_trust(),
        }
        for role, ts in orchestrator.trust_scores.items()
    }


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
    return {"task_id": task_id, "versions": versions}


@router.get("/download/{task_id}")
async def download_package(task_id: str, version: int = Query(0, description="Specific version, 0 = latest")):
    """Download the packaged zip archive for a completed task."""
    if version > 0:
        zip_path = os.path.join(os.getcwd(), "exports", f"{task_id}_v{version}.zip")
    else:
        zip_path = os.path.join(os.getcwd(), "exports", f"{task_id}.zip")
    if not os.path.isfile(zip_path):
        raise HTTPException(status_code=404, detail=f"No package found for task {task_id} v{version}")
    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=f"{task_id}_v{version}.zip" if version > 0 else f"{task_id}.zip",
        headers={"Content-Disposition": f'attachment; filename="{os.path.basename(zip_path)}"'},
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
        orchestrator = await get_orchestrator()
        current = orchestrator.get_state(task_id)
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
            event = await asyncio.wait_for(q.get(), timeout=30)
            await websocket.send_json(event)
    except asyncio.TimeoutError:
        pass
    except WebSocketDisconnect:
        pass
    finally:
        event_bus.unsubscribe(task_id, q)
