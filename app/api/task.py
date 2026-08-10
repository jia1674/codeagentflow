from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db, get_orchestrator
from app.core.exceptions import TaskNotFoundError, TaskInvalidStateError
from app.models.task import Task

router = APIRouter(prefix="/task")


class TaskCreateRequest(BaseModel):
    raw_requirement: str = Field(..., max_length=10000)
    model_provider: Literal["openai", "deepseek", "dashscope", "zhipu", "moonshot", "ollama"] = Field(default="openai")
    enable_context_compress: bool = Field(default=True)
    enable_rag: bool = Field(default=True)
    enable_harness: bool = Field(default=True)
    max_fix_rounds: int = Field(default=5, ge=1, le=10)
    tool_timeout: int = Field(default=60, ge=10, le=300)


@router.post("/create")
async def create_task(req: TaskCreateRequest, db: AsyncSession = Depends(get_db)):
    task = Task(
        raw_requirement=req.raw_requirement,
        status="pending",
        model_config={
            "provider": req.model_provider,
            "enable_context_compress": req.enable_context_compress,
            "enable_rag": req.enable_rag,
            "enable_harness": req.enable_harness,
        },
        max_fix_rounds=req.max_fix_rounds,
    )
    db.add(task)
    await db.flush()
    return {"code": 0, "msg": "success", "data": {"task_id": task.task_id, "status": task.status}}


@router.get("/recent")
async def list_recent_tasks(limit: int = 20, db: AsyncSession = Depends(get_db)):
    """Return recently created tasks for the dashboard overview."""
    result = await db.execute(
        select(Task).order_by(Task.created_at.desc()).limit(min(limit, 50))
    )
    tasks = result.scalars().all()
    return {
        "code": 0,
        "msg": "success",
        "data": [
            {
                "task_id": t.task_id,
                "status": t.status,
                "current_stage": t.current_stage,
                "raw_requirement": (t.raw_requirement[:100] + "..." if len(t.raw_requirement) > 100 else t.raw_requirement),
                "max_fix_rounds": t.max_fix_rounds,
                "created_at": t.created_at.isoformat() if t.created_at else None,
                "completed_at": t.completed_at.isoformat() if t.completed_at else None,
            }
            for t in tasks
        ],
    }


@router.get("/{task_id}")
async def get_task(task_id: str, db: AsyncSession = Depends(get_db)):
    task = await db.scalar(select(Task).where(Task.task_id == task_id))
    if task is None:
        raise TaskNotFoundError(task_id)
    return {
        "code": 0,
        "msg": "success",
        "data": {
            "task_id": task.task_id,
            "status": task.status,
            "current_stage": task.current_stage,
            "raw_requirement": task.raw_requirement,
            "model_config": task.model_config,
            "context_snapshot_id": task.context_snapshot_id,
            "max_fix_rounds": task.max_fix_rounds,
            "harness_batch_id": task.harness_batch_id,
            "quality_score": task.quality_score,
            "created_at": task.created_at.isoformat() if task.created_at else None,
        },
    }


@router.post("/{task_id}/pause")
async def pause_task(task_id: str, db: AsyncSession = Depends(get_db)):
    task = await db.scalar(select(Task).where(Task.task_id == task_id))
    if task is None:
        raise TaskNotFoundError(task_id)
    if task.status != "running":
        raise TaskInvalidStateError(task_id, task.status)
    task.status = "paused"
    await db.flush()
    return {"code": 0, "msg": "success", "data": {"task_id": task_id, "status": "paused"}}


@router.post("/{task_id}/resume")
async def resume_task(task_id: str, db: AsyncSession = Depends(get_db)):
    task = await db.scalar(select(Task).where(Task.task_id == task_id))
    if task is None:
        raise TaskNotFoundError(task_id)
    if task.status not in ("paused", "hitl"):
        raise TaskInvalidStateError(task_id, task.status)
    task.status = "running"
    await db.flush()
    return {"code": 0, "msg": "success", "data": {"task_id": task_id, "status": "running"}}


class HumanInputRequest(BaseModel):
    instruction: str = Field(..., min_length=1, max_length=10000)


@router.post("/{task_id}/human_input")
async def human_input(task_id: str, body: HumanInputRequest, db: AsyncSession = Depends(get_db)):
    """Resume a HITL-paused pipeline with human-supplied correction instruction.

    Delegates to the orchestrator's resume flow so the instruction is routed
    through correction planning and injected into the LangGraph state.
    """
    instruction = body.instruction
    from app.core.deps import get_orchestrator
    from app.correction.planner import build_correction_plan, make_resume_request

    task = await db.scalar(select(Task).where(Task.task_id == task_id))
    if task is None:
        raise TaskNotFoundError(task_id)
    if task.status not in ("hitl", "paused"):
        raise TaskInvalidStateError(task_id, task.status)

    orchestrator = get_orchestrator()
    state = await orchestrator.get_or_recover_state(task_id)
    if state is None:
        raise TaskNotFoundError(task_id)

    if not state.correction_active and not state.hitl_active:
        raise TaskInvalidStateError(task_id, task.status)

    request = make_resume_request(
        None,
        correction_input=instruction,
        confirmed=False,
        fix_type="",
        fix_scope="full",
        hitl_input=instruction,
    )
    plan = build_correction_plan(state, request)

    resolved_state = await orchestrator.resume(
        task_id,
        instruction,
        confirmed=False,
        fix_scope=plan.get("fix_scope", "full"),
        fix_type=plan.get("fix_type", "general"),
    )

    task.status = "running"
    await db.flush()

    return {
        "code": 0,
        "msg": "success",
        "data": {
            "task_id": task_id,
            "status": "completed" if resolved_state.completed else resolved_state.current_stage,
            "correction_active": resolved_state.correction_active,
            "correction_confirmed": resolved_state.correction_confirmed,
            "arbitration_report": resolved_state.arbitration_report,
            "correction_plan": plan,
        },
    }
