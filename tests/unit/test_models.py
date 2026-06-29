from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_task_model_insert(db_session: AsyncSession):
    from app.models.task import Task

    task = Task(raw_requirement="test requirement", status="pending")
    db_session.add(task)
    await db_session.flush()

    result = await db_session.execute(text("SELECT * FROM tasks WHERE task_id = :tid"), {"tid": task.task_id})
    row = result.fetchone()
    assert row is not None


@pytest.mark.asyncio
async def test_context_snapshot_model(db_session: AsyncSession):
    from app.models.context_snapshot import ContextSnapshot

    snap = ContextSnapshot(
        task_id="task_001",
        layer_instant={"text": "hello"},
        total_token=100,
    )
    db_session.add(snap)
    await db_session.flush()
    assert snap.snapshot_id is not None
