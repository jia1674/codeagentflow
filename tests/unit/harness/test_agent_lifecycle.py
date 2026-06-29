from __future__ import annotations

import pytest

from app.core.exceptions import HarnessFuseError, ValidationError
from app.harness.agent_lifecycle import (
    AgentDefinition,
    AgentRegistry,
    AgentStatus,
)


class TestAgentDefinition:
    def test_valid(self):
        d = AgentDefinition(role="test_agent", description="test")
        ok, err = d.validate()
        assert ok
        assert err is None

    def test_missing_role(self):
        d = AgentDefinition(role="")
        ok, err = d.validate()
        assert not ok

    def test_role_must_end_with_agent(self):
        d = AgentDefinition(role="not_valid")
        ok, err = d.validate()
        assert not ok
        assert "_agent" in err

    def test_invalid_permission(self):
        d = AgentDefinition(
            role="test_agent",
            context_permissions={"layer_instant": "super_admin"},
        )
        ok, err = d.validate()
        assert not ok

    def test_invalid_layer_name(self):
        d = AgentDefinition(
            role="test_agent",
            context_permissions={"unknown_layer": "read"},
        )
        ok, err = d.validate()
        assert not ok

    def test_default_values(self):
        d = AgentDefinition(role="test_agent")
        assert d.temperature == 0.2
        assert d.max_tokens == 4096
        assert d.model_provider is None
        assert d.tool_whitelist == []


class TestAgentRegistry:
    @pytest.fixture
    def registry(self):
        AgentRegistry.reset_instance()
        r = AgentRegistry.get_instance()
        yield r
        AgentRegistry.reset_instance()

    def test_register_valid(self, registry):
        d = AgentDefinition(role="code_dev_agent", tool_whitelist=["file.read"])
        registry.register(d)
        assert registry.get_definition("code_dev_agent") is d

    def test_register_invalid_raises(self, registry):
        d = AgentDefinition(role="bad")
        with pytest.raises(ValidationError, match=".*_agent"):
            registry.register(d)

    def test_instantiate(self, registry):
        d = AgentDefinition(role="planning_agent")
        registry.register(d)
        inst = registry.instantiate("planning_agent", "task_001")
        assert inst.status == AgentStatus.VALIDATED
        assert inst.definition.role == "planning_agent"

    def test_instantiate_unknown_role(self, registry):
        with pytest.raises(ValidationError, match="Unknown agent role"):
            registry.instantiate("nonexistent_agent", "task_001")

    def test_full_lifecycle(self, registry):
        d = AgentDefinition(role="unit_test_agent")
        registry.register(d)
        inst = registry.instantiate("unit_test_agent", "task_001")

        registry.start_execution("unit_test_agent", "exec_001")
        assert inst.status == AgentStatus.RUNNING

        registry.complete_execution("unit_test_agent")
        assert inst.status == AgentStatus.COMPLETED
        assert inst.consecutive_failures == 0
        assert inst.trust_score > 0.7

    def test_failure_and_fuse(self, registry):
        d = AgentDefinition(role="static_scan_agent")
        registry.register(d)
        registry.instantiate("static_scan_agent", "task_001")

        for i in range(3):
            registry.start_execution("static_scan_agent", f"exec_{i}")
            registry.fail_execution("static_scan_agent")

        inst = registry.get_agent_instance("static_scan_agent")
        assert inst.status == AgentStatus.FUSED
        assert inst.consecutive_failures >= 3

    def test_un_fuse(self, registry):
        d = AgentDefinition(role="code_review_agent")
        registry.register(d)
        registry.instantiate("code_review_agent", "task_001")

        for i in range(3):
            registry.start_execution("code_review_agent", f"exec_{i}")
            registry.fail_execution("code_review_agent")

        registry.un_fuse("code_review_agent")
        inst = registry.get_agent_instance("code_review_agent")
        assert inst.status == AgentStatus.VALIDATED
        assert inst.consecutive_failures == 0

    def test_destroy(self, registry):
        d = AgentDefinition(role="doc_gen_agent")
        registry.register(d)
        registry.instantiate("doc_gen_agent", "task_001")
        registry.destroy("doc_gen_agent")
        assert registry.get_agent_instance("doc_gen_agent") is None

    def test_start_fused_agent_raises(self, registry):
        d = AgentDefinition(role="planning_agent")
        registry.register(d)
        registry.instantiate("planning_agent", "task_001")

        for i in range(3):
            registry.start_execution("planning_agent", f"exec_{i}")
            registry.fail_execution("planning_agent")

        with pytest.raises(HarnessFuseError):
            registry.start_execution("planning_agent", "exec_004")

    def test_list_definitions(self, registry):
        registry.register(AgentDefinition(role="code_dev_agent"))
        registry.register(AgentDefinition(role="unit_test_agent"))
        agents = registry.list_definitions()
        assert len(agents) == 2
        assert agents[0]["role"] in ("code_dev_agent", "unit_test_agent")

    def test_get_status(self, registry):
        d = AgentDefinition(role="code_dev_agent")
        registry.register(d)
        registry.instantiate("code_dev_agent", "task_001")
        status = registry.get_status("code_dev_agent")
        assert status["registered"] is True
        assert status["status"] == "validated"

    def test_rate_limit(self, registry):
        d = AgentDefinition(role="planning_agent")
        registry.register(d)
        for i in range(10):
            registry.instantiate("planning_agent", f"task_{i}")
            registry.destroy("planning_agent")
        registry._call_counts["planning_agent"] = 10
        with pytest.raises(HarnessFuseError, match="Rate limit"):
            registry.instantiate("planning_agent", "task_011")

    def test_trust_score_updates(self, registry):
        d = AgentDefinition(role="unit_test_agent")
        registry.register(d)
        inst = registry.instantiate("unit_test_agent", "task_001")
        initial = inst.trust_score
        inst.record_success()
        assert inst.trust_score > initial

        for _ in range(3):
            inst.record_failure()
        assert inst.trust_score < initial

    def test_singleton(self):
        a = AgentRegistry.get_instance()
        b = AgentRegistry.get_instance()
        assert a is b
        AgentRegistry.reset_instance()
        c = AgentRegistry.get_instance()
        assert a is not c
        AgentRegistry.reset_instance()
