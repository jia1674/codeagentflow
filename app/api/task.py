from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db
from app.models.task import Task

router = APIRouter(prefix="/task")


class TaskCreateRequest(BaseModel):
    raw_requirement: str = Field(..., max_length=10000)
    model_provider: str = Field(default="openai")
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


@router.get("/{task_id}")
async def get_task(task_id: str, db: AsyncSession = Depends(get_db)):
    from sqlalchemy import select

    task = await db.scalar(select(Task).where(Task.task_id == task_id))
    if task is None:
        return {"code": 5001, "msg": f"Task not found: {task_id}", "data": None}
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
            "created_at": task.created_at.isoformat() if task.created_at else None,
        },
    }


@router.post("/{task_id}/pause")
async def pause_task(task_id: str, db: AsyncSession = Depends(get_db)):
    from sqlalchemy import select

    task = await db.scalar(select(Task).where(Task.task_id == task_id))
    if task is None:
        return {"code": 5001, "msg": f"Task not found: {task_id}", "data": None}
    if task.status != "running":
        return {"code": 5002, "msg": f"Invalid state: {task.status}", "data": None}
    task.status = "paused"
    await db.flush()
    return {"code": 0, "msg": "success", "data": {"task_id": task_id, "status": "paused"}}


@router.post("/{task_id}/resume")
async def resume_task(task_id: str, db: AsyncSession = Depends(get_db)):
    from sqlalchemy import select

    task = await db.scalar(select(Task).where(Task.task_id == task_id))
    if task is None:
        return {"code": 5001, "msg": f"Task not found: {task_id}", "data": None}
    task.status = "running"
    await db.flush()
    return {"code": 0, "msg": "success", "data": {"task_id": task_id, "status": "running"}}


@router.post("/{task_id}/human_input")
async def human_input(task_id: str, instruction: str, db: AsyncSession = Depends(get_db)):
    from sqlalchemy import select

    task = await db.scalar(select(Task).where(Task.task_id == task_id))
    if task is None:
        return {"code": 5001, "msg": f"Task not found: {task_id}", "data": None}
    if task.status != "hitl":
        return {"code": 5002, "msg": f"Task not in HITL state: {task.status}", "data": None}
    return {"code": 0, "msg": "success", "data": {"task_id": task_id, "instruction_received": True}}
