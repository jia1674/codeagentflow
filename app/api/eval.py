from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db

router = APIRouter(prefix="/eval")


@router.get("/{task_id}")
async def get_eval_report(task_id: str, db: AsyncSession = Depends(get_db)):
    return {"code": 0, "msg": "success", "data": None}


@router.get("/log/query")
async def query_logs(
    task_id: str | None = None,
    agent_role: str | None = None,
    level: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    return {"code": 0, "msg": "success", "data": {"logs": []}}
