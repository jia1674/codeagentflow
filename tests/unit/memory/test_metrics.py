from __future__ import annotations

import pytest

from app.memory.metrics import MemoryMetrics


class TestSnapshotDegraded:
    """Test MemoryMetrics.snapshot with no DB — should return status dict."""

    @pytest.mark.asyncio
    async def test_no_db_returns_status(self):
        metrics = MemoryMetrics(session_factory=None)
        snap = await metrics.snapshot()
        assert snap == {"status": "no_db"}

    @pytest.mark.asyncio
    async def test_no_session_factory_always_no_db(self):
        metrics = MemoryMetrics(session_factory=None)
        # Multiple calls should all return the same status
        for _ in range(3):
            snap = await metrics.snapshot()
            assert snap["status"] == "no_db"


class TestMemoryMetricsModel:
    """Verify the metrics data shapes."""

    @pytest.mark.asyncio
    async def test_no_db_response_structure(self):
        metrics = MemoryMetrics(session_factory=None)
        snap = await metrics.snapshot()
        assert set(snap.keys()) == {"status"}
