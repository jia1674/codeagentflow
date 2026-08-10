from __future__ import annotations

import asyncio
import functools
import logging
import threading
import time
from typing import Callable

from app.models.observation_log import ObservationLog

logger = logging.getLogger(__name__)


class ObservationLogger:
    """
    Five-dimension observability logger — singleton.
    All log methods are fire-and-forget to avoid blocking the main flow.
    """

    _instance: ObservationLogger | None = None
    _instance_lock = threading.Lock()

    def __init__(self, buffer_size: int = 1000):
        self._queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=buffer_size)
        self._consumer_task: asyncio.Task | None = None
        self._db_session_factory: Callable | None = None
        self._dropped_count: int = 0

    @classmethod
    def get_instance(cls) -> ObservationLogger:
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls):
        with cls._instance_lock:
            if cls._instance and cls._instance._consumer_task:
                cls._instance._consumer_task.cancel()
            cls._instance = None

    def set_db_factory(self, factory: Callable):
        self._db_session_factory = factory

    async def start(self):
        if self._consumer_task is None:
            self._consumer_task = asyncio.create_task(self._consume())

    async def stop(self):
        if self._consumer_task:
            self._consumer_task.cancel()
            try:
                await self._consumer_task
            except asyncio.CancelledError:
                pass
            self._consumer_task = None

    async def _consume(self):
        """Background consumer — drains the queue and writes to DB."""
        while True:
            record = None
            try:
                record = await asyncio.wait_for(self._queue.get(), timeout=5.0)
                await self._persist(record)
                self._queue.task_done()
            except asyncio.TimeoutError:
                pass
            except asyncio.CancelledError:
                return
            except Exception:
                logger.error(
                    "Failed to persist observation log record",
                    extra={"record_preview": str(record)[:500]},
                    exc_info=True,
                )

    async def _persist(self, record: dict):
        if self._db_session_factory is None:
            return
        if "metadata" in record:
            record["log_extra"] = record.pop("metadata")
        try:
            async with self._db_session_factory() as session:
                log_entry = ObservationLog(**record)
                session.add(log_entry)
                await session.commit()
        except Exception as exc:
            logger.debug(f"Failed to persist observation log: {exc}")

    def _enqueue(self, record: dict):
        # Lazy-start the consumer task if it hasn't been started or crashed.
        # Only starts when an event loop is running (no-op in sync test contexts).
        if self._consumer_task is None or self._consumer_task.done():
            try:
                loop = asyncio.get_running_loop()
                self._consumer_task = loop.create_task(self._consume())
            except RuntimeError:
                pass  # No running loop — consumer can't auto-start
        try:
            self._queue.put_nowait(record)
        except asyncio.QueueFull:
            self._dropped_count += 1
            if self._dropped_count % 100 == 1:
                logger.warning(
                    "Observation queue full — dropped %d records so far",
                    self._dropped_count,
                )

    # ── Dimension 1: Task ──

    def log_task_event(
        self,
        task_id: str,
        event: str,
        snapshot_id: str | None = None,
        batch_id: str | None = None,
        extra: dict | None = None,
    ):
        self._enqueue({
            "task_id": task_id,
            "snapshot_id": snapshot_id,
            "batch_id": batch_id,
            "agent_role": None,
            "tool_name": None,
            "level": "INFO",
            "message": event,
            "metadata": extra,
        })

    # ── Dimension 2: Context ──

    def log_context_compression(
        self,
        task_id: str,
        snapshot_id: str,
        before_tokens: int,
        after_tokens: int,
        method: str,
    ):
        self._enqueue({
            "task_id": task_id,
            "snapshot_id": snapshot_id,
            "batch_id": None,
            "agent_role": None,
            "tool_name": None,
            "level": "INFO",
            "message": f"Context compressed ({method}): {before_tokens} → {after_tokens} tokens",
            "metadata": {
                "dimension": "context",
                "event": "compression",
                "before_tokens": before_tokens,
                "after_tokens": after_tokens,
                "method": method,
            },
        })

    def log_context_snapshot(
        self,
        task_id: str,
        snapshot_id: str,
        action: str,
        total_token: int = 0,
    ):
        self._enqueue({
            "task_id": task_id,
            "snapshot_id": snapshot_id,
            "batch_id": None,
            "agent_role": None,
            "tool_name": None,
            "level": "INFO",
            "message": f"Context snapshot {action}: {snapshot_id} ({total_token} tokens)",
            "metadata": {
                "dimension": "context",
                "event": f"snapshot_{action}",
                "total_token": total_token,
            },
        })

    # ── Dimension 3: Agent ──

    def log_agent_call(
        self,
        task_id: str,
        agent_role: str,
        status: str = "completed",
        input_tokens: int = 0,
        output_tokens: int = 0,
        duration_ms: int = 0,
        fuse_status: str | None = None,
        extra: dict | None = None,
        prompt: str | None = None,
        output: str | None = None,
    ):
        level = "ERROR" if status == "failed" else "INFO"
        metadata: dict = {
            "dimension": "agent",
            "status": status,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "duration_ms": duration_ms,
            "fuse_status": fuse_status,
            **(extra or {}),
        }
        if prompt is not None:
            metadata["prompt_len"] = len(prompt)
        if output is not None:
            metadata["output_len"] = len(output)
        self._enqueue({
            "task_id": task_id,
            "snapshot_id": extra.get("snapshot_id") if extra else None,
            "batch_id": extra.get("batch_id") if extra else None,
            "agent_role": agent_role,
            "tool_name": None,
            "level": level,
            "message": f"Agent {agent_role} {status} ({duration_ms}ms, {input_tokens}+{output_tokens} tokens)",
            "metadata": metadata,
        })

    # ── Dimension 4: MCP Tool ──

    def log_tool_call(
        self,
        task_id: str,
        agent_role: str,
        tool_name: str,
        status: str,
        params: dict | None = None,
        result: str | None = None,
        error: str | None = None,
        blocked: bool = False,
        duration_ms: int = 0,
    ):
        level = "WARNING" if blocked else ("ERROR" if status == "failed" else "INFO")
        self._enqueue({
            "task_id": task_id,
            "snapshot_id": None,
            "batch_id": None,
            "agent_role": agent_role,
            "tool_name": tool_name,
            "level": level,
            "message": f"Tool {tool_name} {status} ({duration_ms}ms)" + (" [BLOCKED]" if blocked else ""),
            "metadata": {
                "dimension": "mcp_tool",
                "status": status,
                "params": params,
                "error": error,
                "blocked": blocked,
                "duration_ms": duration_ms,
            },
        })

    # ── Dimension 5: Model ──

    def log_llm_call(
        self,
        task_id: str | None,
        agent_role: str | None,
        provider: str,
        model: str,
        status: str,
        usage: dict | None = None,
        error: str | None = None,
        duration_ms: int = 0,
    ):
        level = "ERROR" if status == "failed" else "INFO"
        self._enqueue({
            "task_id": task_id,
            "snapshot_id": None,
            "batch_id": None,
            "agent_role": agent_role,
            "tool_name": provider,
            "level": level,
            "message": f"LLM {provider}/{model} {status} ({duration_ms}ms)",
            "metadata": {
                "dimension": "model",
                "provider": provider,
                "model": model,
                "status": status,
                "usage": usage or {},
                "error": error,
                "duration_ms": duration_ms,
            },
        })

    def log_model_fallback(
        self,
        task_id: str,
        from_provider: str,
        to_provider: str,
        reason: str,
    ):
        self._enqueue({
            "task_id": task_id,
            "snapshot_id": None,
            "batch_id": None,
            "agent_role": None,
            "tool_name": from_provider,
            "level": "WARNING",
            "message": f"Model fallback: {from_provider} → {to_provider} — {reason}",
            "metadata": {
                "dimension": "model",
                "event": "fallback",
                "from_provider": from_provider,
                "to_provider": to_provider,
                "reason": reason,
            },
        })

    # ── Harness events ──

    def log_fuse_event(
        self,
        task_id: str,
        agent_role: str,
        reason: str,
    ):
        self._enqueue({
            "task_id": task_id,
            "snapshot_id": None,
            "batch_id": None,
            "agent_role": agent_role,
            "tool_name": None,
            "level": "ERROR",
            "message": f"Fuse triggered for {agent_role}: {reason}",
            "metadata": {
                "dimension": "harness",
                "event": "fuse",
                "reason": reason,
            },
        })

    def log_permission_block(
        self,
        task_id: str,
        agent_role: str,
        tool_name: str,
        reason: str,
    ):
        self._enqueue({
            "task_id": task_id,
            "snapshot_id": None,
            "batch_id": None,
            "agent_role": agent_role,
            "tool_name": tool_name,
            "level": "WARNING",
            "message": f"Permission blocked: {agent_role} → {tool_name} — {reason}",
            "metadata": {
                "dimension": "harness",
                "event": "permission_block",
                "reason": reason,
            },
        })

    # ── Phase 4: Sandbox execution & batch progress ──

    def log_sandbox_execution(
        self,
        task_id: str,
        tool_name: str,
        passed: int,
        failed: int,
        errors: int,
        duration_ms: float,
        peak_memory_mb: float = 0.0,
        blocked: bool = False,
        coverage_line_rate: float | None = None,
        coverage_branch_rate: float | None = None,
    ):
        """Log a sandbox execution event with resource metrics."""
        all_passed = failed == 0 and errors == 0 and passed > 0
        self._enqueue({
            "task_id": task_id,
            "snapshot_id": None,
            "batch_id": None,
            "agent_role": "unit_test_agent",
            "tool_name": tool_name,
            "level": "WARNING" if blocked else ("ERROR" if not all_passed else "INFO"),
            "message": (
                f"Sandbox {tool_name}: {passed}P/{failed}F/{errors}E "
                f"in {duration_ms:.0f}ms (peak {peak_memory_mb:.1f}MB)"
                + (" [BLOCKED]" if blocked else "")
            ),
            "metadata": {
                "dimension": "harness",
                "event": "sandbox_execution",
                "passed": passed,
                "failed": failed,
                "errors": errors,
                "duration_ms": duration_ms,
                "peak_memory_mb": peak_memory_mb,
                "blocked": blocked,
                "coverage_line_rate": coverage_line_rate,
                "coverage_branch_rate": coverage_branch_rate,
            },
        })

    def log_batch_progress(
        self,
        batch_id: str,
        completed: int,
        total: int,
        pass_rate: float = 0.0,
    ):
        """Log batch execution progress."""
        self._enqueue({
            "task_id": None,
            "snapshot_id": None,
            "batch_id": batch_id,
            "agent_role": None,
            "tool_name": None,
            "level": "INFO",
            "message": (
                f"Batch {batch_id}: {completed}/{total} completed "
                f"({pass_rate:.1%} pass rate)"
            ),
            "metadata": {
                "dimension": "harness",
                "event": "batch_progress",
                "completed": completed,
                "total": total,
                "pass_rate": pass_rate,
            },
        })


# ── Decorator for automatic agent call logging ──

def log_agent_call(agent_role: str):
    """Decorator that auto-logs agent execution start/end with timing."""

    def decorator(func):
        @functools.wraps(func)
        async def wrapper(self_or_state, *args, **kwargs):
            observer = ObservationLogger.get_instance()
            task_id = kwargs.get("task_id") or getattr(self_or_state, "task_id", "unknown")
            start = time.monotonic()
            try:
                result = await func(self_or_state, *args, **kwargs)
                elapsed_ms = (time.monotonic() - start) * 1000
                observer.log_agent_call(
                    task_id=task_id if isinstance(task_id, str) else "unknown",
                    agent_role=agent_role,
                    status="success",
                    duration_ms=int(elapsed_ms),
                )
                return result
            except Exception as exc:
                elapsed_ms = (time.monotonic() - start) * 1000
                observer.log_agent_call(
                    task_id=task_id if isinstance(task_id, str) else "unknown",
                    agent_role=agent_role,
                    status="failed",
                    duration_ms=int(elapsed_ms),
                    extra={"error": str(exc)[:500]},
                )
                raise

        return wrapper

    return decorator
