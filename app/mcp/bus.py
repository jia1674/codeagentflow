from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from app.core.exceptions import ValidationError

logger = logging.getLogger(__name__)

MCP_MSG_TYPES = {
    "tool/call",
    "tool/result",
    "agent/request",
    "agent/response",
    "agent/signal",
    "system/error",
}

# JSON-RPC 2.0 standard error codes
# https://www.jsonrpc.org/specification#error_object
MCP_ERROR_CODES = {
    # ── Protocol-level (JSON-RPC 2.0 standard) ──
    "PARSE_ERROR": -32700,
    "INVALID_REQUEST": -32600,
    "METHOD_NOT_FOUND": -32601,
    "INVALID_PARAMS": -32602,
    "INTERNAL_ERROR": -32603,
    # ── Application-level (-32000 to -32099) ──
    "TOOL_NOT_FOUND": -32001,
    "TOOL_EXECUTION_FAILED": -32002,
    "AGENT_NOT_FOUND": -32003,
    "PERMISSION_DENIED": -32004,
    "TIMEOUT": -32005,
    "SANDBOX_REJECTED": -32006,
}


@dataclass
class MCPEnvelope:
    """MCP standard message envelope — immutable after creation."""

    message_id: str
    sender: str
    recipient: str
    type: str
    payload: dict | None = None
    task_id: str = ""
    context_snapshot_id: str = ""
    harness_batch_id: str = ""
    timestamp: float = field(default_factory=time.time)

    def validate(self) -> tuple[bool, str | None]:
        if not self.message_id:
            return False, "message_id is required"
        if not self.sender:
            return False, "sender is required"
        if not self.recipient:
            return False, "recipient is required"
        if self.type not in MCP_MSG_TYPES:
            return False, f"invalid type: {self.type}; allowed: {MCP_MSG_TYPES}"
        return True, None

    def to_dict(self) -> dict:
        return {
            "message_id": self.message_id,
            "sender": self.sender,
            "recipient": self.recipient,
            "type": self.type,
            "payload": self.payload,
            "task_id": self.task_id,
            "context_snapshot_id": self.context_snapshot_id,
            "harness_batch_id": self.harness_batch_id,
            "timestamp": self.timestamp,
        }

    def to_metadata(self) -> dict:
        return {
            "task_id": self.task_id,
            "context_snapshot_id": self.context_snapshot_id,
            "harness_batch_id": self.harness_batch_id,
            "timestamp": self.timestamp,
        }


class MCPMessageBus:
    """In-memory publish/subscribe bus — decouples Agent-Agent and Agent-Tool communication."""

    _instance: MCPMessageBus | None = None
    _instance_lock = threading.Lock()

    def __init__(self):
        self._subscribers: dict[str, list[Callable]] = {}
        self._subs_lock = threading.Lock()
        self._message_log: list[dict] = []
        self._max_log_size: int = 10_000
        self._lock = asyncio.Lock()
        self._db_factory = None

    @classmethod
    def get_instance(cls) -> MCPMessageBus:
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls):
        with cls._instance_lock:
            cls._instance = None

    def set_db_factory(self, factory):
        self._db_factory = factory

    # ── Subscribe / Unsubscribe ──

    def subscribe(self, recipient: str, callback: Callable):
        with self._subs_lock:
            self._subscribers.setdefault(recipient, []).append(callback)
        logger.debug(f"Subscriber added for '{recipient}'")

    def unsubscribe(self, recipient: str, callback: Callable):
        with self._subs_lock:
            subs = self._subscribers.get(recipient, [])
            if callback in subs:
                subs.remove(callback)

    # ── Publish ──

    async def publish(self, envelope: MCPEnvelope) -> str:
        ok, err = envelope.validate()
        if not ok:
            raise ValidationError(f"Invalid MCP envelope: {err}")

        data = envelope.to_dict()
        async with self._lock:
            self._message_log.append(data)
            if len(self._message_log) > self._max_log_size:
                self._message_log = self._message_log[-self._max_log_size // 2 :]

        # Persist to DB
        if self._db_factory:
            try:
                await self._persist(envelope)
            except Exception as exc:
                logger.debug(f"MCP persist skipped: {exc}")

        # Notify subscribers (N16: support both async and sync callbacks)
        subs = self._subscribers.get(envelope.recipient, []) + self._subscribers.get("*", [])
        for cb in subs:
            try:
                if asyncio.iscoroutinefunction(cb):
                    await cb(envelope)
                else:
                    cb(envelope)
            except Exception:
                logger.debug("MCP subscriber callback failed", exc_info=True)

        logger.debug(f"MCP {envelope.type}: {envelope.sender} → {envelope.recipient}")
        return envelope.message_id

    async def _persist(self, envelope: MCPEnvelope):
        from app.models.mcp_message import MCPMessage

        async with self._db_factory() as session:
            msg = MCPMessage(
                message_id=envelope.message_id,
                task_id=envelope.task_id,
                sender=envelope.sender,
                recipient=envelope.recipient,
                type=envelope.type,
                payload=envelope.payload,
                msg_extra=envelope.to_metadata(),
            )
            session.add(msg)
            await session.commit()

    # ── Query ──

    def _filter_in_memory(
        self,
        task_id: str = "",
        sender: str = "",
        msg_type: str = "",
        since: float | None = None,
    ) -> list[dict]:
        msgs = self._message_log
        if task_id:
            msgs = [m for m in msgs if m.get("task_id") == task_id]
        if sender:
            msgs = [m for m in msgs if m.get("sender") == sender]
        if msg_type:
            msgs = [m for m in msgs if m.get("type") == msg_type]
        if since is not None:
            msgs = [m for m in msgs if m.get("timestamp", 0) >= since]
        return list(reversed(msgs))

    async def _query_db(
        self,
        task_id: str = "",
        sender: str = "",
        msg_type: str = "",
        since: float | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """Query historical messages from the database (post-restart fallback)."""
        from datetime import datetime

        from sqlalchemy import select

        from app.models.mcp_message import MCPMessage

        async with self._db_factory() as session:
            stmt = select(MCPMessage).order_by(MCPMessage.created_at.desc()).limit(limit)
            if task_id:
                stmt = stmt.where(MCPMessage.task_id == task_id)
            if sender:
                stmt = stmt.where(MCPMessage.sender == sender)
            if msg_type:
                stmt = stmt.where(MCPMessage.type == msg_type)
            if since is not None:
                stmt = stmt.where(MCPMessage.created_at >= datetime.fromtimestamp(since))
            result = await session.execute(stmt)
            rows = result.scalars().all()
            return [
                {
                    "message_id": r.message_id,
                    "sender": r.sender,
                    "recipient": r.recipient,
                    "type": r.type,
                    "payload": r.payload,
                    "task_id": r.task_id,
                    "timestamp": r.msg_extra.get("timestamp") if r.msg_extra else None,
                }
                for r in rows
            ]

    async def get_messages(
        self,
        task_id: str = "",
        sender: str = "",
        msg_type: str = "",
        limit: int = 50,
        since: float | None = None,
        use_db_fallback: bool = True,
    ) -> list[dict]:
        # 1. Query in-memory log first (fast path)
        results = self._filter_in_memory(task_id, sender, msg_type, since)

        # 2. If results are insufficient and DB is available, supplement from DB
        if len(results) < limit and use_db_fallback and self._db_factory:
            try:
                db_limit = limit - len(results)
                db_results = await self._query_db(task_id, sender, msg_type, since, db_limit)
                # Deduplicate by message_id (memory wins over DB)
                mem_ids = {m["message_id"] for m in results}
                for db_msg in db_results:
                    if db_msg["message_id"] not in mem_ids:
                        results.append(db_msg)
                        mem_ids.add(db_msg["message_id"])
            except Exception as exc:
                logger.debug(f"MCP DB fallback query skipped: {exc}")

        return results[:limit]


class MCPAdapter:
    """Convenience layer over the message bus — standard factory methods for MCP envelopes."""

    def __init__(self, bus: MCPMessageBus | None = None):
        if bus is not None:
            self.bus = bus
        else:
            # Fall back to singleton for backward compat (deprecated path)
            import warnings
            warnings.warn(
                "MCPAdapter created without explicit bus — using get_instance(). "
                "Pass bus explicitly or use deps.get_mcp_bus() instead.",
                DeprecationWarning,
                stacklevel=2,
            )
            self.bus = MCPMessageBus.get_instance()

    @staticmethod
    def new_message_id() -> str:
        import uuid

        return uuid.uuid4().hex[:24]

    async def tool_call(
        self,
        agent_role: str,
        tool_name: str,
        tool_input: dict,
        task_id: str = "",
        context_snapshot_id: str = "",
    ) -> str:
        envelope = MCPEnvelope(
            message_id=self.new_message_id(),
            sender=agent_role,
            recipient=f"tool:{tool_name}",
            type="tool/call",
            payload={"tool": tool_name, "input": tool_input},
            task_id=task_id,
            context_snapshot_id=context_snapshot_id,
        )
        return await self.bus.publish(envelope)

    async def tool_result(
        self,
        tool_name: str,
        agent_role: str,
        result: dict,
        task_id: str = "",
    ) -> str:
        envelope = MCPEnvelope(
            message_id=self.new_message_id(),
            sender=f"tool:{tool_name}",
            recipient=agent_role,
            type="tool/result",
            payload={"tool": tool_name, "result": result},
            task_id=task_id,
        )
        return await self.bus.publish(envelope)

    async def agent_request(
        self,
        sender_role: str,
        recipient_role: str,
        payload: dict,
        task_id: str = "",
    ) -> str:
        envelope = MCPEnvelope(
            message_id=self.new_message_id(),
            sender=sender_role,
            recipient=recipient_role,
            type="agent/request",
            payload=payload,
            task_id=task_id,
        )
        return await self.bus.publish(envelope)

    async def agent_response(
        self,
        sender_role: str,
        recipient_role: str,
        payload: dict,
        task_id: str = "",
    ) -> str:
        envelope = MCPEnvelope(
            message_id=self.new_message_id(),
            sender=sender_role,
            recipient=recipient_role,
            type="agent/response",
            payload=payload,
            task_id=task_id,
        )
        return await self.bus.publish(envelope)

    async def send_signal(
        self,
        sender_role: str,
        recipient_role: str,
        signal: str,
        payload: dict | None = None,
        task_id: str = "",
    ) -> str:
        envelope = MCPEnvelope(
            message_id=self.new_message_id(),
            sender=sender_role,
            recipient=recipient_role,
            type="agent/signal",
            payload={"signal": signal, "data": payload or {}},
            task_id=task_id,
        )
        return await self.bus.publish(envelope)

    async def error(
        self,
        sender: str,
        error_code: str | int,
        error_msg: str,
        task_id: str = "",
    ) -> str:
        """Publish a system/error envelope.

        *error_code* accepts either a key from :data:`MCP_ERROR_CODES`
        (e.g. ``"TOOL_EXECUTION_FAILED"``) or a raw integer code.
        """
        code = MCP_ERROR_CODES.get(error_code, error_code) if isinstance(error_code, str) else error_code
        envelope = MCPEnvelope(
            message_id=self.new_message_id(),
            sender=sender,
            recipient="system",
            type="system/error",
            payload={"code": code, "msg": error_msg},
            task_id=task_id,
        )
        return await self.bus.publish(envelope)
