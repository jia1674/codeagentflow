from __future__ import annotations

import asyncio
import time


class EventBus:
    """In-process pub/sub channel for per-task pipeline events.

    Each task_id maps to a list of subscriber queues.  Subscribers receive
    JSON-serialisable event dicts published by the graph orchestrator.
    """

    def __init__(self) -> None:
        self._queues: dict[str, list[asyncio.Queue[dict]]] = {}

    async def subscribe(self, task_id: str) -> asyncio.Queue[dict]:
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=256)
        self._queues.setdefault(task_id, []).append(q)
        return q

    async def publish(self, task_id: str, event: dict) -> None:
        event.setdefault("timestamp", time.time())
        for q in self._queues.get(task_id, []):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass  # drop on slow consumer

    def unsubscribe(self, task_id: str, q: asyncio.Queue[dict]) -> None:
        queues = self._queues.get(task_id, [])
        try:
            queues.remove(q)
        except ValueError:
            pass
        if not queues:
            self._queues.pop(task_id, None)


event_bus = EventBus()
