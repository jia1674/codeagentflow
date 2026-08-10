from __future__ import annotations

import pytest

from app.core.exceptions import (
    HighRiskOperationError,
    ToolRateLimitError,
    ToolUnauthorizedError,
    ValidationError,
)
from app.harness.sandbox import (
    ASTSafetyChecker,
    IOLimiter,
    RateLimiter,
    SQLGuard,
    SandboxConfig,
    ToolDefinition,
    ToolWhitelist,
)


class TestToolDefinition:
    def test_default_values(self):
        td = ToolDefinition(name="test.tool", tool_type="test")
        assert td.timeout == 60
        assert td.memory_limit_mb == 512
        assert td.cpu_limit == 1.0
        assert td.network_mode == "none"
        assert td.read_only is False

    def test_blocked_modules_default(self):
        td = ToolDefinition(name="t", tool_type="x", blocked_modules={"os.system"})
        assert "os.system" in td.blocked_modules


class TestToolWhitelist:
    def test_register_and_get(self):
        tw = ToolWhitelist()
        tw.register(ToolDefinition(name="test.run", tool_type="exec"))
        assert tw.get("test.run") is not None
        assert tw.get("nonexistent") is None

    def test_list_tools(self):
        tw = ToolWhitelist()
        tw.register(ToolDefinition(name="a.tool", tool_type="a"))
        tw.register(ToolDefinition(name="b.tool", tool_type="b"))
        assert len(tw.list_tools()) == 2

    def test_set_agent_tools(self):
        tw = ToolWhitelist()
        tw.register(ToolDefinition(name="sandbox.execute", tool_type="exec"))
        tw.register(ToolDefinition(name="file.read", tool_type="file"))
        tw.set_agent_tools("code_dev_agent", ["sandbox.execute", "file.read"])
        assert tw.agent_has_tool("code_dev_agent", "sandbox.execute")
        assert tw.agent_has_tool("code_dev_agent", "file.read")
        assert not tw.agent_has_tool("code_dev_agent", "ruf.scan")

    def test_set_agent_tools_unknown_tool_raises(self):
        tw = ToolWhitelist()
        with pytest.raises(ValidationError):
            tw.set_agent_tools("agent", ["nonexistent.tool"])

    def test_authorize_allows(self):
        tw = ToolWhitelist()
        tw.register(ToolDefinition(name="file.read", tool_type="file"))
        tw.set_agent_tools("agent", ["file.read"])
        tw.authorize("agent", "file.read")  # no exception

    def test_authorize_blocks(self):
        tw = ToolWhitelist()
        tw.register(ToolDefinition(name="file.read", tool_type="file"))
        with pytest.raises(ToolUnauthorizedError):
            tw.authorize("agent", "file.read")

    def test_singleton(self):
        a = ToolWhitelist.get_instance()
        b = ToolWhitelist.get_instance()
        assert a is b
        ToolWhitelist.reset_instance()
        c = ToolWhitelist.get_instance()
        assert a is not c
        ToolWhitelist.reset_instance()


class TestRateLimiter:
    async def test_allows_under_limit(self):
        rl = RateLimiter(max_per_window=5, window_seconds=60)
        for _ in range(5):
            await rl.check("agent", "tool")

    async def test_blocks_over_limit(self):
        rl = RateLimiter(max_per_window=2, window_seconds=60)
        await rl.check("agent", "tool")
        await rl.check("agent", "tool")
        with pytest.raises(ToolRateLimitError):
            await rl.check("agent", "tool")

    async def test_reset(self):
        rl = RateLimiter(max_per_window=1, window_seconds=60)
        await rl.check("agent", "tool")
        rl.reset("agent", "tool")
        await rl.check("agent", "tool")  # should not raise

    async def test_per_agent_isolation(self):
        rl = RateLimiter(max_per_window=1, window_seconds=60)
        await rl.check("agent_a", "tool")
        await rl.check("agent_b", "tool")  # different agent, should be fine


class TestSandboxConfig:
    def test_defaults(self):
        sc = SandboxConfig()
        assert sc.memory_limit_mb > 0
        assert sc.cpu_limit > 0
        assert sc.network_mode == "none"

    def test_to_docker_params(self):
        sc = SandboxConfig()
        params = sc.to_docker_params()
        assert "mem_limit" in params
        assert "cpu_limit" in params
        assert params["network_mode"] == "none"


class TestASTSafetyChecker:
    @pytest.fixture
    def checker(self):
        return ASTSafetyChecker()

    def test_safe_code(self, checker):
        ok, err = checker.scan("print('hello')\nx = 1 + 2\n")
        assert ok
        assert err is None

    def test_blocked_import_os(self, checker):
        ok, err = checker.scan("import os\nos.system('rm -rf /')\n")
        assert not ok
        assert "import" in err.lower()

    def test_blocked_import_subprocess(self, checker):
        ok, err = checker.scan("from subprocess import run\nrun(['ls'])\n")
        assert not ok

    def test_blocked_eval(self, checker):
        ok, err = checker.scan("eval('1+1')\n")
        assert not ok
        assert "eval" in err.lower()

    def test_blocked_exec(self, checker):
        ok, err = checker.scan("exec('x=1')\n")
        assert not ok

    def test_syntax_error(self, checker):
        ok, err = checker.scan("def broken(\n")
        assert not ok
        assert "syntax" in err.lower()


class TestSQLGuard:
    def test_safe_select(self):
        guard = SQLGuard()
        ok, _ = guard.check("SELECT * FROM users WHERE id = 1")
        assert ok

    def test_block_delete(self):
        guard = SQLGuard()
        ok, msg = guard.check("DELETE FROM users")
        assert not ok
        assert "DELETE" in msg

    def test_block_drop(self):
        guard = SQLGuard()
        ok, msg = guard.check("DROP TABLE users")
        assert not ok

    def test_block_insert(self):
        guard = SQLGuard()
        ok, _ = guard.check("INSERT INTO users VALUES (1)")
        assert not ok


class TestIOLimiter:
    def test_valid_input(self):
        io = IOLimiter(max_input_chars=100)
        ok, _ = io.validate_input("short input")
        assert ok

    def test_oversize_input(self):
        io = IOLimiter(max_input_chars=10)
        ok, msg = io.validate_input("x" * 101)
        assert not ok

    def test_valid_output(self):
        io = IOLimiter()
        ok, _ = io.validate_output("result")
        assert ok
