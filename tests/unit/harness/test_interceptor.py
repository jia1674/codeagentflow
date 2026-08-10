from __future__ import annotations

import pytest

from app.core.exceptions import (
    HarnessFuseError,
    HighRiskOperationError,
    SandboxExecutionError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnauthorizedError,
)
from app.harness.interceptor import (
    DEFAULT_SEVERITY,
    SEVERITY_RULES,
    ExceptionInterceptor,
    InterceptedError,
    Severity,
)


class TestSeverityRules:
    def test_tool_timeout_is_light(self):
        assert SEVERITY_RULES[ToolTimeoutError] == Severity.LIGHT

    def test_tool_rate_limit_is_light(self):
        assert SEVERITY_RULES[ToolRateLimitError] == Severity.LIGHT

    def test_tool_unauthorized_is_medium(self):
        assert SEVERITY_RULES[ToolUnauthorizedError] == Severity.MEDIUM

    def test_sandbox_error_is_medium(self):
        assert SEVERITY_RULES[SandboxExecutionError] == Severity.MEDIUM

    def test_high_risk_is_heavy(self):
        assert SEVERITY_RULES[HighRiskOperationError] == Severity.HEAVY

    def test_harness_fuse_is_heavy(self):
        assert SEVERITY_RULES[HarnessFuseError] == Severity.HEAVY


class TestExceptionInterceptor:
    @pytest.fixture
    def interceptor(self):
        return ExceptionInterceptor()

    def test_classify_known_exception(self, interceptor):
        exc = ToolTimeoutError("tool")
        assert interceptor.classify(exc) == Severity.LIGHT

    def test_classify_unknown_exception(self, interceptor):
        exc = ValueError("something went wrong")
        assert interceptor.classify(exc) == DEFAULT_SEVERITY

    def test_intercept_light(self, interceptor):
        exc = ToolTimeoutError("test_tool")
        record = interceptor.intercept(exc, agent_role="test_agent", tool_name="test_tool")
        assert record.severity == Severity.LIGHT
        assert record.error_code == 2004

    def test_intercept_medium(self, interceptor):
        exc = ToolUnauthorizedError("blocked_tool")
        record = interceptor.intercept(exc, agent_role="agent")
        assert record.severity == Severity.MEDIUM
        assert record.http_status == 403

    def test_intercept_heavy_raises_fuse(self, interceptor):
        exc = HighRiskOperationError("os.system blocked")
        with pytest.raises(HarnessFuseError):
            interceptor.intercept(exc, agent_role="test_agent")

    def test_intercept_heavy_with_registry(self, interceptor):
        from app.harness.agent_lifecycle import AgentDefinition, AgentRegistry

        AgentRegistry.reset_instance()
        registry = AgentRegistry.get_instance()
        d = AgentDefinition(role="test_agent")
        registry.register(d)
        registry.instantiate("test_agent", "task_001")

        interceptor2 = ExceptionInterceptor(agent_registry=registry)
        with pytest.raises(HarnessFuseError):
            interceptor2.intercept(HighRiskOperationError("blocked"), agent_role="test_agent")

        inst = registry.get_agent_instance("test_agent")
        assert inst.status.value == "fused"
        AgentRegistry.reset_instance()

    def test_intercepted_error_to_dict(self):
        exc = SandboxExecutionError("OOM")
        record = InterceptedError(exc, Severity.MEDIUM, agent_role="code_dev", task_id="t1")
        d = record.to_dict()
        assert d["severity"] == "medium"
        assert d["error_code"] == 2003
        assert d["agent_role"] == "code_dev"
        assert d["task_id"] == "t1"

    def test_intercept_with_observer(self, interceptor):
        called = []

        class FakeObserver:
            def log_fuse_event(self, **kwargs):
                called.append(kwargs)

        interceptor2 = ExceptionInterceptor(observer=FakeObserver())
        interceptor2.intercept(ToolTimeoutError("t"), agent_role="a", task_id="t1")
        assert len(called) == 1
        assert "light" in called[0]["reason"]
        assert "ToolTimeoutError" in called[0]["reason"]
