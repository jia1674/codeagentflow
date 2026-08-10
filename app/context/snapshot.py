from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.context_snapshot import ContextSnapshot

logger = logging.getLogger(__name__)


class SnapshotManager:
    """Handle save/restore of four-layer context snapshots."""

    def __init__(self):
        self._db_session_factory = None

    def set_db_factory(self, factory):
        self._db_session_factory = factory

    async def save(
        self,
        task_id: str,
        layers: dict,
        total_token: int = 0,
        db: AsyncSession | None = None,
    ) -> str:
        """Save current context state to DB. Returns snapshot_id."""
        snapshot_data = {
            "task_id": task_id,
            "layer_instant": layers.get("instant"),
            "layer_short": layers.get("short"),
            "layer_long": layers.get("long"),
            "layer_global": layers.get("global"),
            "total_token": total_token,
        }

        if db is not None:
            return await self._save_with_session(db, snapshot_data)
        elif self._db_session_factory is not None:
            async with self._db_session_factory() as session:
                snap_id = await self._save_with_session(session, snapshot_data)
                await session.commit()
                return snap_id
        else:
            raise RuntimeError("No DB session available for snapshot save")

    async def _save_with_session(self, db: AsyncSession, data: dict) -> str:
        # Atomic UPSERT: single round-trip instead of SELECT + INSERT/UPDATE.
        stmt = pg_insert(ContextSnapshot).values(**data).on_conflict_do_update(
            index_elements=["task_id"],
            set_={
                "layer_instant": data["layer_instant"],
                "layer_short": data["layer_short"],
                "layer_long": data["layer_long"],
                "layer_global": data["layer_global"],
                "total_token": data["total_token"],
                "updated_at": data.get("updated_at", None),
            },
        )
        result = await db.execute(stmt)
        await db.flush()
        # Return the snapshot_id — for a new insert the DB assigns it;
        # for an update we fetch the existing row.
        snap = await db.scalar(
            select(ContextSnapshot).where(ContextSnapshot.task_id == data["task_id"])
        )
        return snap.snapshot_id if snap else ""

    async def load(
        self,
        task_id: str,
        db: AsyncSession | None = None,
    ) -> dict | None:
        """Load saved context snapshot. Returns dict of layer data."""
        if db is not None:
            return await self._load_with_session(db, task_id)
        elif self._db_session_factory is not None:
            async with self._db_session_factory() as session:
                return await self._load_with_session(session, task_id)
        return None

    async def _load_with_session(self, db: AsyncSession, task_id: str) -> dict | None:
        snap = await db.scalar(
            select(ContextSnapshot).where(ContextSnapshot.task_id == task_id)
        )
        if snap is None:
            logger.warning(f"No snapshot found for task {task_id}")
            return None

        return {
            "snapshot_id": snap.snapshot_id,
            "task_id": snap.task_id,
            "instant": snap.layer_instant or {},
            "short": snap.layer_short or {},
            "long": snap.layer_long or {},
            "global": snap.layer_global or {},
            "total_token": snap.total_token or 0,
        }
