from __future__ import annotations

from app.agents.base import (
    _ROLE_SYSTEM_PROMPTS,
    AgentBase,
    AgentOutput,
    create_agent,
)
from app.agents.contracts import validate_agent_output
from app.agents.prompts import load_prompt
from app.agents.self_check import check_agent_output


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
    """Agent instances are now created via the unified factory."""

    def test_planning_agent_system_prompt(self):
        a = create_agent("planning_agent")
        assert a is not None
        assert a.prompt_version == "v1"
        assert "sub_tasks" in a.system_prompt
        assert a.role == "planning_agent"

    def test_code_dev_agent_role(self):
        a = create_agent("code_dev_agent")
        assert a is not None
        assert a.role == "code_dev_agent"

    def test_unit_test_agent_role(self):
        a = create_agent("unit_test_agent")
        assert a is not None
        assert a.role == "unit_test_agent"

    def test_static_scan_agent_role(self):
        a = create_agent("static_scan_agent")
        assert a is not None
        assert a.role == "static_scan_agent"

    def test_code_review_agent_role(self):
        a = create_agent("code_review_agent")
        assert a is not None
        assert a.role == "code_review_agent"

    def test_doc_gen_agent_role(self):
        a = create_agent("doc_gen_agent")
        assert a is not None
        assert a.role == "doc_gen_agent"


class TestAgentFactory:
    def test_create_valid_agents(self):
        for role in [
            "planning_agent", "code_dev_agent", "unit_test_agent",
            "static_scan_agent", "code_review_agent", "doc_gen_agent",
            "arbitration_agent",
        ]:
            agent = create_agent(role)
            assert agent is not None, f"create_agent({role!r}) returned None"
            assert agent.role == role
            assert agent.system_prompt, f"{role} has no system prompt"

    def test_create_arbitration_is_arbitration_agent(self):
        """create_agent returns ArbitrationAgent for the arbitration_agent role."""
        agent = create_agent("arbitration_agent")
        assert agent is not None
        assert agent.role == "arbitration_agent"
        assert hasattr(agent, "arbitrate"), (
            "create_agent returns ArbitrationAgent with full arbitrate/record_arbitration_result API"
        )

    def test_create_unknown_returns_none(self):
        assert create_agent("nonexistent") is None

    def test_agent_classes_registry_completeness(self):
        expected = {
            "clarify_agent",
            "planning_agent", "code_dev_agent", "unit_test_agent",
            "static_scan_agent", "code_review_agent", "doc_gen_agent",
        }
        assert set(_ROLE_SYSTEM_PROMPTS) == expected


class TestPromptVersioning:
    def test_load_prompt_from_config(self):
        template = load_prompt("code_dev_agent", "fallback", "v1")
        assert template.role == "code_dev_agent"
        assert template.version == "v1"
        assert "files" in template.system_prompt
        assert template.source_path.endswith("code_dev_agent.v1.yaml")

    def test_load_prompt_fallback_for_missing_version(self):
        template = load_prompt("code_dev_agent", "fallback prompt", "missing")
        assert template.version == "builtin"
        assert template.system_prompt == "fallback prompt"
        assert template.source_path == ""

    def test_create_agent_with_prompt_version(self):
        agent = create_agent("unit_test_agent", prompt_version="v1")
        assert agent is not None
        assert agent.prompt_version == "v1"
        assert "coverage_estimate" in agent.system_prompt


class TestAgentContracts:
    def test_validate_planning_output_adds_defaults(self):
        normalized, errors = validate_agent_output(
            "planning_agent",
            {
                "sub_tasks": [{"task_id": "T1", "description": "实现 CLI"}],
                "test_plan": [{"scenario": "CLI help"}],
                "doc_plan": "README 快速开始",
                "confidence": 0.8,
            },
        )
        assert errors == []
        assert normalized["sub_tasks"][0]["files_to_create"] == []
        assert normalized["data_models"] == []
        assert normalized["test_plan"] == ["CLI help"]
        assert normalized["doc_plan"] == ["README 快速开始"]
        assert normalized["confidence"] == 0.8

    def test_validate_code_dev_output_rejects_wrong_shape(self):
        normalized, errors = validate_agent_output("code_dev_agent", ["not", "object"])
        assert errors
        assert normalized["raw"] == ["not", "object"]

    def test_validate_scan_output_reports_contract_errors(self):
        normalized, errors = validate_agent_output(
            "static_scan_agent",
            {"issues": [{"file": "a.py", "line": 1, "severity": "urgent", "rule": "X", "message": "bad"}]},
        )
        assert errors
        assert "contract_errors" in normalized

    def test_validate_arbitration_coerces_structured_suggested_fix(self):
        normalized, errors = validate_agent_output(
            "arbitration_agent",
            {
                "suggested_fix": {
                    "target_node": "code_dev",
                    "target_files": ["backend/auth.py"],
                    "verification": "pytest tests/test_auth.py",
                },
                "fix_plan": {"target_node": "code_dev", "target_files": ["backend/auth.py"]},
            },
        )
        assert errors == []
        assert '"target_node": "code_dev"' in normalized["suggested_fix"]
        assert normalized["fix_plan"]["target_files"] == ["backend/auth.py"]

    def test_validate_generated_file_normalizes_absolute_path(self):
        normalized, errors = validate_agent_output(
            "code_dev_agent",
            {
                "files": [
                    {
                        "path": "/Users/jiaxun/项目/AgentProject/workdir/backend/main.py",
                        "content": "def main() -> None:\n    print('ok')\n",
                    }
                ]
            },
        )
        assert errors == []
        assert normalized["files"][0]["path"] == "backend/main.py"

    def test_validate_code_dev_coerces_single_file_shape(self):
        normalized, errors = validate_agent_output(
            "code_dev_agent",
            {"path": "backend/main.py", "code": "def main() -> None:\n    pass\n"},
        )
        assert errors == []
        assert normalized["files"] == [{"path": "backend/main.py", "content": "def main() -> None:\n    pass\n"}]

    def test_validate_code_dev_coerces_file_mapping(self):
        normalized, errors = validate_agent_output(
            "code_dev_agent",
            {"generated_files": {"backend/main.py": "print('ok')\n", "requirements.txt": "fastapi\n"}},
        )
        assert errors == []
        assert {f["path"] for f in normalized["files"]} == {"backend/main.py", "requirements.txt"}


class TestAgentSelfCheck:
    def test_code_dev_rejects_placeholder_files(self):
        result = check_agent_output(
            "code_dev_agent",
            {"files": [{"path": "app/service.py", "content": "def build():\n    raise NotImplementedError\n"}]},
        )
        assert result.passed is False
        assert result.retryable is True
        assert any("占位实现" in issue for issue in result.issues)

    def test_code_dev_allows_ellipsis_in_string_literals(self):
        result = check_agent_output(
            "code_dev_agent",
            {"files": [{"path": "app/service.py", "content": "def message() -> str:\n    return 'loading...'\n"}]},
        )
        assert result.passed is True

    def test_code_dev_rejects_function_body_ellipsis(self):
        result = check_agent_output(
            "code_dev_agent",
            {"files": [{"path": "app/service.py", "content": "def build() -> None:\n    ...\n"}]},
        )
        assert result.passed is False
        assert any("... 占位" in issue for issue in result.issues)

    def test_code_dev_allows_marker_class_pass(self):
        result = check_agent_output(
            "code_dev_agent",
            {
                "files": [
                    {
                        "path": "backend/models.py",
                        "content": "from sqlalchemy.orm import DeclarativeBase\n\n\nclass Base(DeclarativeBase):\n    pass\n",
                    }
                ]
            },
        )
        assert result.passed is True

    def test_code_dev_still_rejects_function_pass(self):
        result = check_agent_output(
            "code_dev_agent",
            {"files": [{"path": "app/service.py", "content": "def build() -> None:\n    pass\n"}]},
        )
        assert result.passed is False
        assert any("pass 占位" in issue for issue in result.issues)

    def test_code_dev_allows_empty_init_files(self):
        result = check_agent_output(
            "code_dev_agent",
            {"files": [{"path": "app/__init__.py", "content": ""}]},
        )
        assert result.passed is True

    def test_unit_test_requires_asserts(self):
        result = check_agent_output(
            "unit_test_agent",
            {"tests": [{"path": "tests/test_app.py", "content": "def test_x():\n    value = 1\n"}]},
        )
        assert result.passed is False
        assert any("缺少 assert" in issue for issue in result.issues)

    def test_unit_test_low_coverage_without_tests_is_non_blocking(self):
        result = check_agent_output(
            "unit_test_agent",
            {"tests": [], "coverage_estimate": 0.2},
        )
        assert result.passed is True

    def test_doc_gen_requires_sections(self):
        result = check_agent_output(
            "doc_gen_agent",
            {"sections": []},
        )
        assert result.passed is False
        assert "sections" in " ".join(result.issues)

    def test_doc_gen_accepts_heading_sections(self):
        normalized, errors = validate_agent_output(
            "doc_gen_agent",
            {"sections": [{"heading": "概述", "content": "demo"}]},
        )
        assert errors == []
        assert normalized["sections"][0]["title"] == "概述"
        result = check_agent_output("doc_gen_agent", normalized)
        assert result.passed is True

    def test_static_scan_clean_output_passes(self):
        result = check_agent_output("static_scan_agent", {"issues": [], "summary": "clean"})
        assert result.passed is True
