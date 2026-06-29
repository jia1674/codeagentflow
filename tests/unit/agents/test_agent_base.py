from __future__ import annotations

import pytest

from app.agents.base import (
    AGENT_CLASSES,
    PLANNING_SYSTEM,
    AgentBase,
    AgentOutput,
    CodeDevAgent,
    CodeReviewAgent,
    DocGenAgent,
    PlanningAgent,
    StaticScanAgent,
    UnitTestAgent,
    create_agent,
)


class TestAgentOutput:
    def test_default_values(self):
        o = AgentOutput(agent_role="test", output_content={"a": 1}, confidence=0.8)
        assert o.agent_role == "test"
        assert o.output_content == {"a": 1}
        assert o.confidence == 0.8
        assert o.raw_json == {}
        assert o.duration_ms == 0.0

    def test_confidence_clamped(self):
        """AgentBase.execute clamps confidence to [0, 1] — test that an AgentOutput can hold it."""
        o = AgentOutput(agent_role="x", output_content={}, confidence=1.5)
        assert o.confidence == 1.5  # raw value, clamping happens in execute()


class TestAgentBase:
    def test_init_stores_role_and_prompt(self):
        agent = AgentBase(role="test_agent", system_prompt="You are a test.")
        assert agent.role == "test_agent"
        assert agent.system_prompt == "You are a test."
        assert agent.llm is None
        assert agent.obs is None

    def test_extract_json_direct(self):
        result = AgentBase._extract_json('{"key": "value"}')
        assert result == {"key": "value"}

    def test_extract_json_markdown_fence(self):
        result = AgentBase._extract_json('```json\n{"a": 1}\n```')
        assert result == {"a": 1}

    def test_extract_json_nested_braces(self):
        result = AgentBase._extract_json('Some text {"outer": {"inner": 42}} more')
        assert result == {"outer": {"inner": 42}}

    def test_extract_json_invalid_fallback(self):
        result = AgentBase._extract_json("not json at all")
        assert result == {"raw": "not json at all"}

    def test_extract_json_empty(self):
        result = AgentBase._extract_json("")
        assert result == {"raw": ""}

    def test_extract_json_array(self):
        """JSON arrays are valid JSON — parsed by json.loads."""
        result = AgentBase._extract_json("[1, 2, 3]")
        assert result == [1, 2, 3]


class TestAgentSubclasses:
    def test_planning_agent_system_prompt(self):
        a = PlanningAgent()
        assert a.system_prompt == PLANNING_SYSTEM
        assert a.role == "planning_agent"

    def test_code_dev_agent_role(self):
        a = CodeDevAgent()
        assert a.role == "code_dev_agent"

    def test_unit_test_agent_role(self):
        a = UnitTestAgent()
        assert a.role == "unit_test_agent"

    def test_static_scan_agent_role(self):
        a = StaticScanAgent()
        assert a.role == "static_scan_agent"

    def test_code_review_agent_role(self):
        a = CodeReviewAgent()
        assert a.role == "code_review_agent"

    def test_doc_gen_agent_role(self):
        a = DocGenAgent()
        assert a.role == "doc_gen_agent"


class TestAgentFactory:
    def test_create_valid_agents(self):
        for role in [
            "planning_agent", "code_dev_agent", "unit_test_agent",
            "static_scan_agent", "code_review_agent", "doc_gen_agent",
        ]:
            agent = create_agent(role)
            assert agent is not None
            assert agent.role == role

    def test_create_arbitration_returns_none(self):
        assert create_agent("arbitration_agent") is None

    def test_create_unknown_returns_none(self):
        assert create_agent("nonexistent") is None

    def test_agent_classes_registry_completeness(self):
        expected = {
            "planning_agent", "code_dev_agent", "unit_test_agent",
            "static_scan_agent", "code_review_agent", "doc_gen_agent",
            "arbitration_agent",
        }
        assert set(AGENT_CLASSES) == expected
