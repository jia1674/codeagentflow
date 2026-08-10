from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_health_check(client: AsyncClient):
    resp = await client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "version" in data


@pytest.mark.asyncio
async def test_create_task(client: AsyncClient, db_session: AsyncSession):
    """Requires a real PostgreSQL connection — skipped when DB is unavailable."""
    resp = await client.post(
        "/api/task/create",
        json={"raw_requirement": "开发一个FastAPI接口"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["code"] == 0
    assert "task_id" in data["data"]


@pytest.mark.asyncio
async def test_get_task_not_found(client: AsyncClient, db_session: AsyncSession):
    """Requires a real PostgreSQL connection — skipped when DB is unavailable."""
    resp = await client.get("/api/task/nonexistent")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_mcp_tool_list(client: AsyncClient):
    resp = await client.get("/api/mcp/tool/list")
    assert resp.status_code == 200
    data = resp.json()
    assert data["code"] == 0


@pytest.mark.asyncio
async def test_context_snapshot(client: AsyncClient, db_session: AsyncSession):
    """Requires a real PostgreSQL connection — skipped when DB is unavailable."""
    resp = await client.get("/api/context/snapshot/task_001")
    assert resp.status_code == 200
