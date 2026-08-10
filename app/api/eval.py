from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from app.core.deps import get_orchestrator

router = APIRouter(prefix="/eval")


@router.get("/{task_id}")
async def get_eval_report(task_id: str):
    """Aggregate pipeline quality metrics for *task_id*.

    Returns an :class:`EvalResult` computed from the task's final
    pipeline state.  Full RAGAS integration (FP-016) → V2.
    """
    from app.eval import aggregate_metrics

    orchestrator = get_orchestrator()
    # Use async recovery path so episode-stored state can be restored
    state = await orchestrator.get_or_recover_state(task_id)
    if state is None:
        return JSONResponse(status_code=404, content={
            "code": 5001, "msg": f"Task not found: {task_id}", "data": None,
        })
    state_dict = state.model_dump()
    result = aggregate_metrics(state_dict)
    return JSONResponse(content={
        "code": 0,
        "msg": "success",
        "data": {
            "task_id": result.task_id,
            "overall_score": result.overall_score,
            "passed": result.passed,
            "dimensions": result.dimensions,
        },
    })


@router.get("/log/query")
async def query_logs(
    task_id: str | None = Query(None),
    agent_role: str | None = Query(None),
    level: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
):
    """Query evaluation logs from the observation store.

    Accepts optional *task_id*, *agent_role*, and *level* filters.
    Returns matching observation entries.
    """
    # Deferred to V2: full RAGAS eval log pipeline.
    # For now, return a structured placeholder pointing to the observation API.
    filters = {}
    if task_id:
        filters["task_id"] = task_id
    if agent_role:
        filters["agent_role"] = agent_role
    if level:
        filters["level"] = level

    return JSONResponse(content={
        "code": 0,
        "msg": "success",
        "data": {
            "logs": [],
            "filters": filters,
            "note": "Full evaluation log query (RAGAS) deferred to V2. "
                    "Use /api/observability/logs for raw observation data.",
        },
    })
