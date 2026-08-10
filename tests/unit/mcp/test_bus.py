from __future__ import annotations

import pytest

from app.core.exceptions import ValidationError
from app.mcp.bus import MCPAdapter, MCPEnvelope, MCPMessageBus, MCP_ERROR_CODES, MCP_MSG_TYPES


class TestMCPEnvelope:
    def test_valid(self):
        env = MCPEnvelope(
            message_id="msg_001",
            sender="planning_agent",
            recipient="code_dev_agent",
            type="tool/call",
            payload={"tool": "sandbox"},
            task_id="task_001",
        )
        ok, err = env.validate()
        assert ok
        assert err is None

    def test_missing_message_id(self):
        env = MCPEnvelope(message_id="", sender="a", recipient="b", type="tool/call")
        ok, _ = env.validate()
        assert not ok

    def test_invalid_type(self):
        env = MCPEnvelope(message_id="x", sender="a", recipient="b", type="bad/type")
        ok, err = env.validate()
        assert not ok
        assert "invalid type" in err

    def test_to_dict(self):
        env = MCPEnvelope(
            message_id="m1",
            sender="s",
            recipient="r",
            type="agent/request",
            payload={"k": "v"},
            task_id="t1",
        )
        d = env.to_dict()
        assert d["message_id"] == "m1"
        assert d["sender"] == "s"
        assert d["payload"] == {"k": "v"}

    def test_to_metadata(self):
        env = MCPEnvelope(
            message_id="m1",
            sender="s",
            recipient="r",
            type="tool/call",
            task_id="t1",
            context_snapshot_id="cs1",
        )
        meta = env.to_metadata()
        assert meta["task_id"] == "t1"
        assert meta["context_snapshot_id"] == "cs1"

    def test_timestamp_generated(self):
        env = MCPEnvelope(message_id="x", sender="a", recipient="b", type="system/error")
        assert env.timestamp > 0


class TestMCPMessageBus:
    @pytest.fixture
    def bus(self):
        MCPMessageBus.reset_instance()
        b = MCPMessageBus.get_instance()
        yield b
        MCPMessageBus.reset_instance()

    @pytest.mark.asyncio
    async def test_publish_valid(self, bus):
        env = MCPEnvelope(
            message_id="msg_1",
            sender="agent_a",
            recipient="agent_b",
            type="tool/call",
            payload={},
        )
        msg_id = await bus.publish(env)
        assert msg_id == "msg_1"

    @pytest.mark.asyncio
    async def test_publish_invalid_raises(self, bus):
        env = MCPEnvelope(message_id="", sender="a", recipient="b", type="tool/call")
        with pytest.raises(ValidationError):
            await bus.publish(env)

    @pytest.mark.asyncio
    async def test_subscriber_notified(self, bus):
        received: list[MCPEnvelope] = []

        def callback(env):
            received.append(env)

        bus.subscribe("agent_b", callback)
        env = MCPEnvelope(
            message_id="msg_2",
            sender="agent_a",
            recipient="agent_b",
            type="tool/call",
        )
        await bus.publish(env)
        assert len(received) == 1
        assert received[0].message_id == "msg_2"

    @pytest.mark.asyncio
    async def test_wildcard_subscriber(self, bus):
        received: list[MCPEnvelope] = []

        def callback(env):
            received.append(env)

        bus.subscribe("*", callback)
        await bus.publish(
            MCPEnvelope(message_id="m1", sender="a", recipient="b", type="agent/request")
        )
        await bus.publish(
            MCPEnvelope(message_id="m2", sender="c", recipient="d", type="system/error")
        )
        assert len(received) == 2

    @pytest.mark.asyncio
    async def test_get_messages(self, bus):
        await bus.publish(
            MCPEnvelope(
                message_id="m1",
                sender="planning_agent",
                recipient="code_dev_agent",
                type="agent/request",
                task_id="task_001",
            )
        )
        await bus.publish(
            MCPEnvelope(
                message_id="m2",
                sender="code_dev_agent",
                recipient="unit_test_agent",
                type="tool/call",
                task_id="task_001",
            )
        )
        result = await bus.get_messages(task_id="task_001")
        assert len(result) == 2

    @pytest.mark.asyncio
    async def test_get_messages_filtered(self, bus):
        await bus.publish(
            MCPEnvelope(
                message_id="m1",
                sender="planning",
                recipient="code_dev",
                type="agent/request",
                task_id="t1",
            )
        )
        await bus.publish(
            MCPEnvelope(
                message_id="m2",
                sender="code_dev",
                recipient="unit_test",
                type="tool/call",
                task_id="t2",
            )
        )
        result = await bus.get_messages(sender="planning")
        assert len(result) == 1
        assert result[0]["message_id"] == "m1"

    @pytest.mark.asyncio
    async def test_message_log_size_cap(self, bus):
        bus._max_log_size = 5
        for i in range(20):
            await bus.publish(
                MCPEnvelope(
                    message_id=f"m{i}",
                    sender="a",
                    recipient="b",
                    type="tool/call",
                )
            )
        assert len(bus._message_log) <= bus._max_log_size


class TestMCPAdapter:
    @pytest.fixture
    def adapter(self):
        MCPMessageBus.reset_instance()
        bus = MCPMessageBus.get_instance()
        a = MCPAdapter(bus)
        yield a
        MCPMessageBus.reset_instance()

    @pytest.mark.asyncio
    async def test_tool_call(self, adapter):
        msg_id = await adapter.tool_call(
            "code_dev_agent", "sandbox.execute", {"code": "print(1)"}, task_id="t1"
        )
        assert msg_id

    @pytest.mark.asyncio
    async def test_tool_result(self, adapter):
        msg_id = await adapter.tool_result(
            "sandbox.execute", "code_dev_agent", {"stdout": "hello"}, task_id="t1"
        )
        assert msg_id

    @pytest.mark.asyncio
    async def test_agent_request_response(self, adapter):
        req_id = await adapter.agent_request(
            "planning_agent", "code_dev_agent", {"instruction": "build API"}
        )
        resp_id = await adapter.agent_response(
            "code_dev_agent", "planning_agent", {"result": "done"}
        )
        assert req_id
        assert resp_id
        assert req_id != resp_id

    @pytest.mark.asyncio
    async def test_send_signal(self, adapter):
        msg_id = await adapter.send_signal(
            "arbitration_agent", "code_dev_agent", "FIX_REQUIRED", {"conflict": "test"}
        )
        assert msg_id

    @pytest.mark.asyncio
    async def test_error(self, adapter):
        msg_id = await adapter.error(
            "sandbox", 2003, "Execution failed", task_id="t1"
        )
        assert msg_id

    def test_new_message_id_unique(self):
        ids = {MCPAdapter.new_message_id() for _ in range(100)}
        assert len(ids) == 100

    def test_msg_types_defined(self):
        assert "tool/call" in MCP_MSG_TYPES
        assert "tool/result" in MCP_MSG_TYPES
        assert "agent/request" in MCP_MSG_TYPES
        assert "agent/response" in MCP_MSG_TYPES
        assert "agent/signal" in MCP_MSG_TYPES
        assert "system/error" in MCP_MSG_TYPES


class TestMCPErrorCodes:
    """JSON-RPC 2.0 standard error code compliance."""

    def test_protocol_level_codes_are_standard(self):
        """Protocol-level codes must be in [-32768, -32600] per JSON-RPC 2.0."""
        protocol_codes = {
            "PARSE_ERROR": MCP_ERROR_CODES["PARSE_ERROR"],
            "INVALID_REQUEST": MCP_ERROR_CODES["INVALID_REQUEST"],
            "METHOD_NOT_FOUND": MCP_ERROR_CODES["METHOD_NOT_FOUND"],
            "INVALID_PARAMS": MCP_ERROR_CODES["INVALID_PARAMS"],
            "INTERNAL_ERROR": MCP_ERROR_CODES["INTERNAL_ERROR"],
        }
        for name, code in protocol_codes.items():
            assert -32768 <= code <= -32600, f"{name}={code} not in JSON-RPC 2.0 protocol range"

    def test_application_level_codes_are_in_range(self):
        """Application-level codes must be in [-32099, -32000]."""
        app_codes = {
            k: v for k, v in MCP_ERROR_CODES.items()
            if k not in ("PARSE_ERROR", "INVALID_REQUEST", "METHOD_NOT_FOUND",
                         "INVALID_PARAMS", "INTERNAL_ERROR")
        }
        for name, code in app_codes.items():
            assert -32099 <= code <= -32000, f"{name}={code} not in application error range"

    def test_all_error_codes_are_unique(self):
        """No duplicate error codes."""
        codes = list(MCP_ERROR_CODES.values())
        assert len(codes) == len(set(codes))

    @pytest.mark.asyncio
    async def test_adapter_error_with_string_code(self):
        """MCPAdapter.error() accepts string key from MCP_ERROR_CODES."""
        MCPMessageBus.reset_instance()
        bus = MCPMessageBus.get_instance()
        adapter = MCPAdapter(bus)
        msg_id = await adapter.error(
            "sandbox", "TOOL_EXECUTION_FAILED", "sandbox.execute timeout", task_id="t1"
        )
        assert msg_id
        # Verify the numeric code was resolved
        msgs = await bus.get_messages(task_id="t1")
        payload = msgs[0]["payload"]
        assert payload["code"] == MCP_ERROR_CODES["TOOL_EXECUTION_FAILED"]
        MCPMessageBus.reset_instance()

    @pytest.mark.asyncio
    async def test_adapter_error_with_raw_int_code(self):
        """MCPAdapter.error() still accepts raw int codes for backward compat."""
        MCPMessageBus.reset_instance()
        bus = MCPMessageBus.get_instance()
        adapter = MCPAdapter(bus)
        msg_id = await adapter.error("sandbox", 500, "custom error", task_id="t2")
        assert msg_id
        msgs = await bus.get_messages(task_id="t2")
        assert msgs[0]["payload"]["code"] == 500
        MCPMessageBus.reset_instance()
