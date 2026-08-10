from __future__ import annotations

import asyncio
import logging
import time

logger = logging.getLogger(__name__)


class EventBus:
    """In-process pub/sub channel for per-task pipeline events.

    Each task_id maps to a list of subscriber queues.  Subscribers receive
    JSON-serialisable event dicts published by the graph orchestrator.

    Stale queues (dead consumers) are lazily evicted during publish when the
    per-task queue count exceeds 100 entries.
    """

    _QUEUE_MAXSIZE: int = 1024       # max events buffered per subscriber queue
    _CLEANUP_INTERVAL: float = 300.0  # seconds between stale-queue eviction sweeps

    def __init__(self) -> None:
        self._queues: dict[str, list[asyncio.Queue[dict]]] = {}
        self._lock = asyncio.Lock()
        self._last_cleanup = 0.0
        # A2A message buffer: per-task list of agent-to-agent messages.
        # Separate from the subscriber queues so late subscribers can still
        # receive messages published before they subscribed.
        self._a2a_buffer: dict[str, list[dict]] = {}

    async def subscribe(self, task_id: str) -> asyncio.Queue[dict]:
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=self._QUEUE_MAXSIZE)
        async with self._lock:
            self._queues.setdefault(task_id, []).append(q)
        return q

    async def publish(self, task_id: str, event: dict) -> None:
        # P3-2: guard against None / non-dict events
        if event is None or not isinstance(event, dict):
            logger.warning("EventBus: ignoring non-dict event for task=%s type=%s", task_id, type(event).__name__)
            return
        event.setdefault("timestamp", time.time())
        async with self._lock:
            for q in self._queues.get(task_id, []):
                try:
                    q.put_nowait(event)
                except asyncio.QueueFull:
                    # P2-4: drain the oldest event to make room instead of silently
                    # dropping the newest; this preserves liveness at the cost of
                    # one stale event.
                    try:
                        q.get_nowait()
                        q.put_nowait(event)
                    except (asyncio.QueueEmpty, asyncio.QueueFull):
                        pass
                    logger.warning(
                        "EventBus queue full for task=%s event=%s — drained oldest to "
                        "make room",
                        task_id,
                        event.get("event", event.get("type", "unknown")),
                    )

            # Lazy eviction: prune task_id entries with no remaining subscribers.
            # Runs at most once per _CLEANUP_INTERVAL to avoid per-publish overhead.
            now = time.time()
            if now - self._last_cleanup > self._CLEANUP_INTERVAL:
                self._queues = {
                    tid: qs for tid, qs in self._queues.items() if qs
                }
                self._last_cleanup = now

    async def unsubscribe(self, task_id: str, q: asyncio.Queue[dict]) -> None:
        async with self._lock:
            queues = self._queues.get(task_id, [])
            try:
                queues.remove(q)
            except ValueError:
                pass
            if not queues:
                self._queues.pop(task_id, None)


    # ── Agent-to-Agent (A2A) direct messaging (P3-22) ──

    async def send_to_agent(
        self,
        task_id: str,
        from_agent: str,
        to_agent: str,
        message_type: str,
        payload: dict,
        priority: int = 0,
    ) -> None:
        """Send a direct message from one agent to another.

        Messages are stored in an A2A buffer so the target agent can
        retrieve them later, even if it subscribes after the message was sent.
        """
        msg = {
            "event": "a2a_message",
            "from_agent": from_agent,
            "to_agent": to_agent,
            "message_type": message_type,
            "payload": payload,
            "priority": priority,
            "timestamp": time.time(),
        }
        async with self._lock:
            self._a2a_buffer.setdefault(task_id, []).append(msg)
            # Cap buffer at 512 messages per task
            if len(self._a2a_buffer[task_id]) > 512:
                self._a2a_buffer[task_id] = self._a2a_buffer[task_id][-256:]
        # Publish to live subscribers (outside lock to avoid deadlock)
        await self.publish(task_id, msg)

    async def receive_agent_messages(
        self,
        task_id: str,
        agent_role: str,
        since: float = 0.0,
    ) -> list[dict]:
        """Collect A2A messages addressed to ``agent_role`` for ``task_id``.

        Reads from the A2A message buffer (not the subscriber queues), so
        messages are NOT consumed — the agent can read them multiple times
        until the task completes.

        Only returns messages published after ``since`` (epoch seconds).
        """
        async with self._lock:
            all_msgs = self._a2a_buffer.get(task_id, [])
            messages = [
                m for m in all_msgs
                if m.get("to_agent") == agent_role
                and m.get("timestamp", 0) > since
            ]

        # Sort by priority (descending) then timestamp
        messages.sort(key=lambda m: (-m.get("priority", 0), m.get("timestamp", 0)))
        return messages

    async def broadcast_to_agents(
        self,
        task_id: str,
        from_agent: str,
        message_type: str,
        payload: dict,
        target_roles: list[str] | None = None,
    ) -> None:
        """Broadcast a message to multiple agents (or all if target_roles is None)."""
        base_event = {
            "event": "a2a_broadcast",
            "from_agent": from_agent,
            "message_type": message_type,
            "payload": payload,
            "timestamp": time.time(),
        }
        # Build messages under lock, then publish outside lock to avoid deadlock
        to_publish: list[dict] = []
        async with self._lock:
            buf = self._a2a_buffer.setdefault(task_id, [])
            if target_roles:
                for role in target_roles:
                    msg = {**base_event, "to_agent": role}
                    buf.append(msg)
                    to_publish.append(msg)
            else:
                msg = {**base_event, "to_agent": "*"}
                buf.append(msg)
                to_publish.append(msg)

        for msg in to_publish:
            await self.publish(task_id, msg)


event_bus = EventBus()
