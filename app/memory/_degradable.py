"""DegradableStore — base class for stores that gracefully degrade when DB is down.

Shared by :class:`EpisodeStore` and :class:`SemanticStore` to avoid
duplicating the retry-with-cooldown database access pattern.
"""

from __future__ import annotations

import logging
import time as _time

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = logging.getLogger(__name__)

_DB_RETRY_INTERVAL = 30.0  # seconds between reconnection attempts after a fault


class DegradableStore:
    """Mixin with automatic DB degradation and self-healing reconnection.

    When ``session_factory()`` throws, the store enters *degraded mode*
    (``_db_ok = False``).  After ``_DB_RETRY_INTERVAL`` seconds it
    automatically probes the database again — a single successful
    ``session_factory()`` call restores normal operation.

    Usage::

        class MyStore(DegradableStore):
            def __init__(self, session_factory=None):
                super().__init__(session_factory)

            async def do_work(self):
                db = await self._db()
                if db is None:
                    return  # degraded mode
                ...
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession] | None = None):
        self._session_factory = session_factory
        self._db_ok = True
        self._last_db_fault = 0.0

    async def _db(self) -> AsyncSession | None:
        """Return a new DB session, with automatic retry after transient faults.

        Returns ``None`` when the database is unreachable — callers should
        fall back to a degraded code path (e.g. skip persistence).
        """
        if not self._session_factory:
            return None
        if not self._db_ok:
            if _time.monotonic() - self._last_db_fault < _DB_RETRY_INTERVAL:
                return None  # cooldown — don't hammer the DB
            # Probe: try to reconnect
            try:
                session = self._session_factory()
                self._db_ok = True
                logger.info(
                    "%s: database reconnected, resuming normal operation",
                    type(self).__name__,
                )
                return session
            except Exception:
                self._last_db_fault = _time.monotonic()
                return None
        try:
            return self._session_factory()
        except Exception:
            self._db_ok = False
            self._last_db_fault = _time.monotonic()
            logger.warning(
                "%s: database unavailable, entering degraded mode (retry in %.0fs)",
                type(self).__name__,
                _DB_RETRY_INTERVAL,
            )
            return None
