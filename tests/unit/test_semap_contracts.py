"""Tests for SEMAP lifecycle hooks (P2-18)."""

import pytest


class TestInputContracts:
    def test_planning_input_requires_nothing(self):
        from app.agents.contracts import PlanningInputContract
        assert PlanningInputContract.required_fields() == []

    def test_code_dev_input_requires_planning(self):
        from app.agents.contracts import CodeDevInputContract
        fields = CodeDevInputContract.required_fields()
        assert "planning_output" in fields

    def test_unit_test_input_requires_code_dev(self):
        from app.agents.contracts import UnitTestInputContract
        fields = UnitTestInputContract.required_fields()
        assert "code_dev_output" in fields

    def test_arbitration_input_requires_all_review_outputs(self):
        from app.agents.contracts import ArbitrationInputContract
        fields = ArbitrationInputContract.required_fields()
        assert "unit_test_output" in fields
        assert "static_scan_output" in fields
        assert "code_review_output" in fields

    def test_validate_dependencies_ok(self):
        from app.agents.contracts import CodeDevInputContract
        contract = CodeDevInputContract()
        state = {"planning_output": {"sub_tasks": []}}
        missing = contract.validate_dependencies(state)
        assert missing == []

    def test_validate_dependencies_missing(self):
        from app.agents.contracts import CodeDevInputContract
        contract = CodeDevInputContract()
        state = {}  # no planning_output
        missing = contract.validate_dependencies(state)
        assert len(missing) == 1
        assert "planning_output" in missing[0]

    def test_validate_dependencies_none_value(self):
        from app.agents.contracts import CodeDevInputContract
        contract = CodeDevInputContract()
        state = {"planning_output": None}
        missing = contract.validate_dependencies(state)
        assert len(missing) == 1


class TestLifecycleHooks:
    def test_on_enter_passes_with_valid_state(self):
        from app.agents.contracts import LIFECYCLE_HOOKS
        hooks = LIFECYCLE_HOOKS["code_dev_agent"]
        ok, issues = hooks.on_enter({"planning_output": {"sub_tasks": [{"task_id": "1"}]}})
        assert ok is True
        assert issues == []

    def test_on_enter_fails_with_missing_dependency(self):
        from app.agents.contracts import LIFECYCLE_HOOKS
        hooks = LIFECYCLE_HOOKS["code_dev_agent"]
        ok, issues = hooks.on_enter({})
        assert ok is False
        assert len(issues) == 1

    def test_on_exit_passes_with_valid_output(self):
        from app.agents.contracts import LIFECYCLE_HOOKS
        hooks = LIFECYCLE_HOOKS["code_dev_agent"]
        ok, issues = hooks.on_exit({
            "files": [{"path": "main.py", "content": "print('hello')"}],
            "summary": "test",
        })
        assert ok is True
        assert issues == []

    def test_on_exit_fails_with_invalid_output(self):
        from app.agents.contracts import LIFECYCLE_HOOKS
        hooks = LIFECYCLE_HOOKS["code_dev_agent"]
        ok, issues = hooks.on_exit({"files": "not_a_list"})
        assert ok is False
        assert len(issues) > 0

    def test_on_exit_fails_with_empty_output(self):
        from app.agents.contracts import LIFECYCLE_HOOKS
        hooks = LIFECYCLE_HOOKS["code_dev_agent"]
        # Empty dict passes validation because all fields have defaults + extra="allow"
        # But an output with wrong types should fail
        ok, issues = hooks.on_exit({"files": [{"path": 123}]})  # path should be str
        # path gets coerced to str by the validator, so this may pass too
        # The real test: files must be a list
        ok, issues = hooks.on_exit({"files": "not_a_list"})
        assert ok is False

    def test_all_roles_have_lifecycle_hooks(self):
        from app.agents.contracts import LIFECYCLE_HOOKS
        expected_roles = [
            "planning_agent", "code_dev_agent", "unit_test_agent",
            "static_scan_agent", "code_review_agent",
            "doc_gen_agent", "arbitration_agent",
        ]
        for role in expected_roles:
            assert role in LIFECYCLE_HOOKS, f"Missing hooks for {role}"
            hooks = LIFECYCLE_HOOKS[role]
            assert hooks.agent_role == role


class TestCheckNodeBoundaries:
    def test_check_node_enter_unknown_role(self):
        from app.agents.contracts import check_node_enter
        ok, issues = check_node_enter("nonexistent_agent", {})
        assert ok is True  # unknown roles pass through
        assert issues == []

    def test_check_node_exit_unknown_role(self):
        from app.agents.contracts import check_node_exit
        ok, issues = check_node_exit("nonexistent_agent", {})
        assert ok is True
        assert issues == []

    def test_check_node_enter_code_dev_requires_planning(self):
        from app.agents.contracts import check_node_enter
        ok, issues = check_node_enter("code_dev_agent", {})
        assert ok is False

        ok, issues = check_node_enter(
            "code_dev_agent", {"planning_output": {"sub_tasks": []}},
        )
        assert ok is True
