"""Unit tests for app.core.event_bus — EventBus pub/sub."""

from __future__ import annotations

import asyncio

import pytest

from app.core.event_bus import EventBus, event_bus


class TestEventBusBasics:
    """Core subscribe / publish / unsubscribe lifecycle."""

    async def test_subscribe_returns_queue(self):
        bus = EventBus()
        q = await bus.subscribe("task-1")
        assert isinstance(q, asyncio.Queue)

    async def test_publish_delivers_to_subscriber(self):
        bus = EventBus()
        q = await bus.subscribe("task-1")
        await bus.publish("task-1", {"event": "test", "data": 42})
        event = await q.get()
        assert event["event"] == "test"
        assert event["data"] == 42

    async def test_publish_adds_timestamp(self):
        bus = EventBus()
        q = await bus.subscribe("task-1")
        await bus.publish("task-1", {"type": "progress"})
        event = await q.get()
        assert "timestamp" in event

    async def test_multiple_subscribers_same_task(self):
        bus = EventBus()
        q1 = await bus.subscribe("task-1")
        q2 = await bus.subscribe("task-1")
        await bus.publish("task-1", {"event": "broadcast"})
        e1 = await q1.get()
        e2 = await q2.get()
        assert e1["event"] == "broadcast"
        assert e2["event"] == "broadcast"

    async def test_publish_different_tasks_isolated(self):
        bus = EventBus()
        q_a = await bus.subscribe("task-a")
        q_b = await bus.subscribe("task-b")
        await bus.publish("task-a", {"event": "only-a"})
        assert q_a.qsize() == 1
        assert q_b.qsize() == 0

    async def test_publish_no_subscribers_no_error(self):
        """Publishing to a task_id with no subscribers is a silent no-op."""
        bus = EventBus()
        await bus.publish("task-nonexistent", {"event": "orphan"})
        # No exception raised

    async def test_unsubscribe_removes_queue(self):
        bus = EventBus()
        q = await bus.subscribe("task-1")
        await bus.unsubscribe("task-1", q)
        await bus.publish("task-1", {"event": "after_unsub"})
        assert q.qsize() == 0
        # Internal bookkeeping: task_id entry should be cleaned up
        assert "task-1" not in bus._queues

    async def test_unsubscribe_unknown_queue_no_error(self):
        bus = EventBus()
        q = asyncio.Queue()
        # Should not raise — silently ignored via ValueError catch
        await bus.unsubscribe("task-1", q)

    async def test_unsubscribe_unknown_task_no_error(self):
        bus = EventBus()
        q = asyncio.Queue()
        await bus.unsubscribe("nonexistent", q)

    async def test_double_unsubscribe_no_error(self):
        bus = EventBus()
        q = await bus.subscribe("task-1")
        await bus.unsubscribe("task-1", q)
        await bus.unsubscribe("task-1", q)  # second call — no-op

    async def test_unsubscribe_keeps_other_subscribers(self):
        bus = EventBus()
        q1 = await bus.subscribe("task-1")
        q2 = await bus.subscribe("task-1")
        await bus.unsubscribe("task-1", q1)
        await bus.publish("task-1", {"event": "post"})
        # q1 should be empty, q2 should receive
        assert q1.qsize() == 0
        assert q2.qsize() == 1


class TestEventBusEdgeCases:
    """Guard logic and edge-case handling."""

    async def test_publish_rejects_none(self):
        bus = EventBus()
        q = await bus.subscribe("task-1")
        await bus.publish("task-1", None)  # type: ignore[arg-type]
        assert q.qsize() == 0

    async def test_publish_rejects_non_dict(self):
        bus = EventBus()
        q = await bus.subscribe("task-1")
        await bus.publish("task-1", "just a string")  # type: ignore[arg-type]
        assert q.qsize() == 0

    async def test_queue_full_drains_oldest(self):
        """When queue is full, the oldest event is dropped to make room."""
        bus = EventBus()
        # Create a tiny queue (maxsize=1) so the second put fills it
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=1)
        async with bus._lock:
            bus._queues.setdefault("task-1", []).append(q)
        await bus.publish("task-1", {"event": "first"})
        assert q.qsize() == 1
        await bus.publish("task-1", {"event": "second"})
        # The oldest ("first") should have been drained; "second" is in the queue
        assert q.qsize() == 1
        event = await q.get()
        assert event["event"] == "second"

    async def test_concurrent_publish_subscribe(self):
        """Multiple publishers and subscribers should not corrupt internal state."""
        bus = EventBus()

        async def publisher(task_id: str, count: int):
            for i in range(count):
                await bus.publish(task_id, {"event": f"msg-{i}"})
                await asyncio.sleep(0)  # yield to other tasks

        async def subscriber(task_id: str):
            q = await bus.subscribe(task_id)
            received: list[dict] = []
            for _ in range(5):
                try:
                    event = await asyncio.wait_for(q.get(), timeout=0.5)
                    received.append(event)
                except asyncio.TimeoutError:
                    break
            return received

        sub_task = asyncio.create_task(subscriber("concurrent-task"))
        await asyncio.sleep(0.01)  # let subscriber register
        pub_a = asyncio.create_task(publisher("concurrent-task", 3))
        pub_b = asyncio.create_task(publisher("concurrent-task", 3))
        await asyncio.gather(pub_a, pub_b)
        received = await sub_task
        assert len(received) == 5  # we only wait for 5

    async def test_lazy_cleanup_evicts_empty_task_ids(self):
        """After unsubscribe, lazy cleanup should eventually remove empty entries."""
        bus = EventBus()
        bus._last_cleanup = 0.0  # force cleanup eligibility
        q = await bus.subscribe("task-ephemeral")
        await bus.unsubscribe("task-ephemeral", q)
        # Trigger cleanup by publishing to another task
        await bus.publish("task-other", {"event": "trigger"})
        assert "task-ephemeral" not in bus._queues


class TestGlobalEventBus:
    """The module-level singleton should be usable out of the box."""

    async def test_singleton_exists(self):
        assert isinstance(event_bus, EventBus)

    async def test_singleton_pub_sub(self):
        q = await event_bus.subscribe("singleton-test")
        await event_bus.publish("singleton-test", {"x": 1})
        event = await q.get()
        assert event["x"] == 1
        await event_bus.unsubscribe("singleton-test", q)
