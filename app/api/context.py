from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.context.manager import ContextManager
from app.core.deps import get_db, get_context_manager
from app.core.exceptions import ContextSnapshotNotFoundError

router = APIRouter(prefix="/context")


class LongContextRequest(BaseModel):
    text: str = Field(..., max_length=50000)
    agent_role: str = Field(default="planning_agent")


class ConfigUpdateRequest(BaseModel):
    key: str = Field(...)
    value: str = Field(...)
    agent_role: str = Field(default="planning_agent")


@router.post("/snapshot/save")
async def save_snapshot(
    task_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
    ctx: ContextManager = Depends(get_context_manager),
):
    snap_id = await ctx.save_snapshot(task_id, db)
    return {
        "code": 0,
        "msg": "success",
        "data": {
            "snapshot_id": snap_id,
            "task_id": task_id,
            "total_token": ctx.get_total_tokens(),
        },
    }


@router.get("/snapshot/{task_id}")
async def get_snapshot(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    ctx: ContextManager = Depends(get_context_manager),
):
    data = await ctx.snapshot.load(task_id, db)
    if data is None:
        raise ContextSnapshotNotFoundError(task_id)
    return {"code": 0, "msg": "success", "data": data}


@router.post("/long/add")
async def add_long_context(
    req: LongContextRequest,
    ctx: ContextManager = Depends(get_context_manager),
):
    ctx.set_long_chunks(
        req.agent_role,
        [{"chunk_id": f"manual_{uuid.uuid4().hex[:12]}", "chunk_content": req.text}],
    )
    return {"code": 0, "msg": "success", "data": {"added": True}}


@router.put("/config/update")
async def update_config(
    req: ConfigUpdateRequest,
    ctx: ContextManager = Depends(get_context_manager),
):
    if req.key == "code_standards":
        ctx.global_ctx.code_standards = req.value
    elif req.key == "tech_constraints":
        ctx.global_ctx.tech_constraints = req.value
    elif req.key == "fixed_prompt":
        ctx.global_ctx.fixed_prompt = req.value
    ctx.global_ctx._rebuild()
    return {"code": 0, "msg": "success", "data": {"key": req.key, "updated": True}}


@router.get("/token/count")
async def token_count(
    task_id: str | None = None,
    ctx: ContextManager = Depends(get_context_manager),
):
    return {
        "code": 0,
        "msg": "success",
        "data": {
            "layers": ctx.get_layer_token_counts(),
            "total_token": ctx.get_total_tokens(),
        },
    }
