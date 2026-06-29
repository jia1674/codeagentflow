from __future__ import annotations

import asyncio
import logging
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

    def __init__(self):
        self._subscribers: dict[str, list[Callable]] = {}
        self._message_log: list[dict] = []
        self._max_log_size: int = 10_000
        self._lock = asyncio.Lock()
        self._db_factory = None

    @classmethod
    def get_instance(cls) -> MCPMessageBus:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls):
        cls._instance = None

    def set_db_factory(self, factory):
        self._db_factory = factory

    # ── Subscribe / Unsubscribe ──

    def subscribe(self, recipient: str, callback: Callable):
        self._subscribers.setdefault(recipient, []).append(callback)
        logger.debug(f"Subscriber added for '{recipient}'")

    def unsubscribe(self, recipient: str, callback: Callable):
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

        # Notify subscribers
        subs = self._subscribers.get(envelope.recipient, []) + self._subscribers.get("*", [])
        _ = [cb(envelope) for cb in subs]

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
                msg_metadata=envelope.to_metadata(),
            )
            session.add(msg)
            await session.commit()

    # ── Query ──

    async def get_messages(self, task_id: str = "", sender: str = "", msg_type: str = "", limit: int = 50) -> list[dict]:
        msgs = self._message_log
        if task_id:
            msgs = [m for m in msgs if m.get("task_id") == task_id]
        if sender:
            msgs = [m for m in msgs if m.get("sender") == sender]
        if msg_type:
            msgs = [m for m in msgs if m.get("type") == msg_type]
        return list(reversed(msgs))[-limit:]


class MCPAdapter:
    """Convenience layer over the message bus — standard factory methods for MCP envelopes."""

    def __init__(self, bus: MCPMessageBus | None = None):
        self.bus = bus or MCPMessageBus.get_instance()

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
        error_code: int,
        error_msg: str,
        task_id: str = "",
    ) -> str:
        envelope = MCPEnvelope(
            message_id=self.new_message_id(),
            sender=sender,
            recipient="system",
            type="system/error",
            payload={"code": error_code, "msg": error_msg},
            task_id=task_id,
        )
        return await self.bus.publish(envelope)
