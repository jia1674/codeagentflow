from __future__ import annotations

import pytest

from app.orchestration.graph import (
    NODE_ARBITRATION,
    NODE_CODE_DEV,
    NODE_CODE_REVIEW,
    NODE_CORRECTION,
    NODE_DOC_PACKAGE,
    NODE_PLANNING,
    NODE_STATIC_SCAN,
    NODE_UNIT_TEST,
    AgentOrchestrator,
)
from app.orchestration.state import (
    CorrectionInstruction,
    FixScope,
    FixType,
    GlobalState,
)


class TestGlobalState:
    def test_default_values(self):
        s = GlobalState()
        assert s.task_id == ""
        assert s.requirement == ""
        assert s.current_stage == "planning"
        assert s.completed is False
        assert s.hitl_active is False
        assert s.fix_count == 0
        assert s.planning_output is None
        assert s.code_dev_output is None

    def test_partial_init(self):
        s = GlobalState(task_id="task_001", requirement="Build an API")
        assert s.task_id == "task_001"
        assert s.requirement == "Build an API"

    def test_agent_output_fields(self):
        s = GlobalState(
            planning_output={"sub_tasks": []},
            code_dev_output={"files": [{"path": "x.py", "content": "def f(): pass"}]},
            agent_confidences={"planning_agent": 0.9, "code_dev_agent": 0.85},
        )
        assert s.planning_output == {"sub_tasks": []}
        assert s.code_dev_output is not None
        assert s.agent_confidences["code_dev_agent"] == 0.85

    def test_arbitration_fields(self):
        s = GlobalState(
            arbitration_report={"level": "mild", "next_action": "fix_once"},
            fix_count=1,
            hitl_active=False,
        )
        assert s.fix_count == 1
        assert s.arbitration_report["next_action"] == "fix_once"

    def test_metadata_fields(self):
        s = GlobalState(
            node_timings={"planning": 1.5, "code_dev": 3.2},
            token_usage={"planning": 500, "code_dev": 1200},
            mcp_messages=[{"type": "test"}],
        )
        assert s.node_timings["planning"] == 1.5
        assert s.token_usage["code_dev"] == 1200
        assert len(s.mcp_messages) == 1


class TestAgentOrchestrator:
    @pytest.fixture
    def orch(self):
        return AgentOrchestrator()

    def test_build_graph(self, orch):
        graph = orch.build()
        nodes = list(graph.nodes.keys())
        expected = [
            "__start__",
            NODE_PLANNING,
            NODE_CODE_DEV,
            NODE_UNIT_TEST,
            NODE_STATIC_SCAN,
            NODE_CODE_REVIEW,
            NODE_ARBITRATION,
            NODE_CORRECTION,
            NODE_DOC_PACKAGE,
        ]
        for node in expected:
            assert node in nodes, f"Node {node} missing from graph"

    def test_graph_has_all_nodes(self, orch):
        graph = orch.build()
        assert NODE_PLANNING in graph.nodes
        assert NODE_CODE_DEV in graph.nodes
        assert NODE_UNIT_TEST in graph.nodes
        assert NODE_STATIC_SCAN in graph.nodes
        assert NODE_CODE_REVIEW in graph.nodes
        assert NODE_ARBITRATION in graph.nodes
        assert NODE_CORRECTION in graph.nodes
        assert NODE_DOC_PACKAGE in graph.nodes

    def test_graph_is_singleton(self, orch):
        g1 = orch.build()
        g2 = orch.build()
        assert g1 is g2

    def test_graph_reset(self, orch):
        g1 = orch.build()
        orch.reset()
        g2 = orch.build()
        # _graph intentionally cached across resets to preserve checkpointer state
        assert g1 is g2

    def test_trust_scores_initialized(self, orch):
        assert "planning_agent" in orch.trust_scores
        assert "code_dev_agent" in orch.trust_scores
        assert "unit_test_agent" in orch.trust_scores
        assert "doc_package_agent" in orch.trust_scores
        assert len(orch.trust_scores) == 6

    def test_trust_scores_reset(self, orch):
        orch.trust_scores["code_dev_agent"].record_result(False)
        assert orch.trust_scores["code_dev_agent"].recent_success_rate < 0.65
        orch.reset()
        assert orch.trust_scores["code_dev_agent"].recent_success_rate == 0.65

    def test_routing_confirmed_goes_to_doc_package(self, orch):
        state = GlobalState(correction_confirmed=True)
        result = orch._route_correction(state)
        assert result == "to_doc_package"

    def test_routing_not_confirmed_goes_to_unit_test(self, orch):
        state = GlobalState(correction_confirmed=False)
        result = orch._route_correction(state)
        assert result == "to_unit_test"

    def test_routing_default_not_confirmed(self, orch):
        state = GlobalState()
        result = orch._route_correction(state)
        assert result == "to_unit_test"

    def test_routing_doc_only_to_doc_package(self, orch):
        state = GlobalState(
            correction_confirmed=False,
            fix_scope=FixScope.DOC_ONLY,
        )
        result = orch._route_correction(state)
        assert result == "to_doc_package"

    def test_routing_config_to_doc_package(self, orch):
        state = GlobalState(
            correction_confirmed=False,
            fix_scope=FixScope.CONFIG,
        )
        result = orch._route_correction(state)
        assert result == "to_doc_package"

    def test_routing_test_only_to_unit_test(self, orch):
        state = GlobalState(
            correction_confirmed=False,
            fix_scope=FixScope.TEST_ONLY,
        )
        result = orch._route_correction(state)
        assert result == "to_unit_test"

    def test_routing_full_to_unit_test(self, orch):
        state = GlobalState(
            correction_confirmed=False,
            fix_scope=FixScope.FULL,
        )
        result = orch._route_correction(state)
        assert result == "to_unit_test"

    def test_parse_correction_instruction_security_keyword(self, orch):
        instr = orch._parse_correction_instruction("修复 SQL 注入漏洞，添加参数校验")
        assert instr.fix_type == FixType.SECURITY

    def test_parse_correction_instruction_coverage_keyword(self, orch):
        instr = orch._parse_correction_instruction("增加单元测试覆盖率，补充边界条件")
        assert instr.fix_type == FixType.COVERAGE

    def test_parse_correction_instruction_logic_keyword(self, orch):
        instr = orch._parse_correction_instruction("修复登录流程中的逻辑错误")
        assert instr.fix_type == FixType.LOGIC

    def test_parse_correction_instruction_performance_keyword(self, orch):
        instr = orch._parse_correction_instruction("优化数据库查询效率，减少响应时间")
        assert instr.fix_type == FixType.PERFORMANCE

    def test_parse_correction_instruction_json_input(self, orch):
        instr = orch._parse_correction_instruction(
            '{"fix_type": "logic", "instruction": "fix loop condition", "priority": "high"}'
        )
        assert instr.fix_type == FixType.LOGIC
        assert instr.instruction == "fix loop condition"
        assert instr.priority == "high"

    def test_format_correction_note_targeted(self, orch):
        instr = CorrectionInstruction(fix_type=FixType.SECURITY, instruction="修复注入漏洞")
        state = GlobalState(
            correction_input="修复注入漏洞",
            correction_instruction=instr,
        )
        # security → static_scan gets it, unit_test shouldn't
        note_scan = orch._format_correction_note(state, "static_scan_agent")
        assert "修正指令" in note_scan
        assert "修复注入漏洞" in note_scan
        note_test = orch._format_correction_note(state, "unit_test_agent")
        assert note_test == ""

    def test_format_correction_note_general_broadcasts(self, orch):
        instr = CorrectionInstruction(fix_type=FixType.GENERAL, instruction="全面修复")
        state = GlobalState(
            correction_input="全面修复",
            correction_instruction=instr,
        )
        # general → all agents get it
        note = orch._format_correction_note(state, "unit_test_agent")
        assert "修正指令" in note
        assert "全面修复" in note

    def test_take_snapshot_captures_state(self, orch):
        state = GlobalState(
            code_dev_output={"files": [{"path": "x.py", "content": "print(1)"}]},
            unit_test_output={"tests": [{"name": "t1"}, {"name": "t2"}]},
            static_scan_output={"issues": [{"id": 1}]},
            code_review_output={"must_fix": [{"id": 1}, {"id": 2}]},
        )
        snap = orch._take_snapshot(state)
        assert "code_dev_files_hash" in snap
        assert snap["unit_test_count"] == 2
        assert snap["static_scan_issue_count"] == 1
        assert snap["code_review_must_fix_count"] == 2

    def test_compute_diff_no_change(self, orch):
        snap = {"code_dev_files_hash": "abc", "unit_test_count": 3,
                "static_scan_issue_count": 1, "code_review_must_fix_count": 2}
        diff = orch._compute_diff_summary(snap, snap)
        assert "未变化" in diff

    def test_compute_diff_code_changed(self, orch):
        before = {"code_dev_files_hash": "abc", "unit_test_count": 3,
                  "static_scan_issue_count": 1, "code_review_must_fix_count": 2}
        after = {"code_dev_files_hash": "def", "unit_test_count": 3,
                 "static_scan_issue_count": 1, "code_review_must_fix_count": 2}
        diff = orch._compute_diff_summary(before, after)
        assert "已变更" in diff

    def test_agent_instances_created(self, orch):
        assert orch.planning is not None
        assert orch.code_dev is not None
        assert orch.unit_test is not None
        assert orch.static_scan is not None
        assert orch.code_review is not None
        assert orch.doc_gen is not None
        assert orch.arbitration is not None

    def test_collect_outputs_empty(self, orch):
        state = GlobalState()
        outputs = orch._collect_outputs(state)
        assert outputs == []

    def test_collect_outputs_partial(self, orch):
        state = GlobalState(
            planning_output={"sub_tasks": [{"phase": "编码", "description": "test"}]},
            code_dev_output={"files": [{"path": "x.py", "content": "def f(): pass"}]},
            agent_confidences={"planning_agent": 0.9, "code_dev_agent": 0.85},
        )
        outputs = orch._collect_outputs(state)
        assert len(outputs) == 2
        roles = {o.agent_role for o in outputs}
        assert roles == {"planning_agent", "code_dev_agent"}

    def test_collect_outputs_all(self, orch):
        state = GlobalState(
            planning_output={"sub_tasks": []},
            code_dev_output={"files": []},
            unit_test_output={"tests": []},
            static_scan_output={"issues": []},
            code_review_output={"reviews": []},
            agent_confidences={
                "planning_agent": 0.9,
                "code_dev_agent": 0.85,
                "unit_test_agent": 0.8,
                "static_scan_agent": 0.95,
                "code_review_agent": 0.75,
            },
        )
        outputs = orch._collect_outputs(state)
        assert len(outputs) == 5

    def test_fmt_plan(self, orch):
        state = GlobalState(planning_output={
            "sub_tasks": [
                {"phase": "编码", "description": "Implement API", "acceptance": "Passes tests"},
                {"phase": "测试", "description": "Write tests", "acceptance": "90% coverage"},
            ]
        })
        text = orch._fmt_plan(state)
        assert "Implement API" in text
        assert "Write tests" in text

    def test_fmt_code(self, orch):
        state = GlobalState(code_dev_output={
            "files": [
                {"path": "app/api.py", "content": "from fastapi import FastAPI"},
                {"path": "app/models.py", "content": "class User:\n    pass"},
            ]
        })
        text = orch._fmt_code(state)
        assert "app/api.py" in text
        assert "FastAPI" in text

    def test_fmt_scan(self, orch):
        state = GlobalState(static_scan_output={
            "summary": "Found 3 issues",
            "issues": [
                {"severity": "high", "file": "x.py", "line": 10, "message": "Use of eval"},
            ]
        })
        text = orch._fmt_scan(state)
        assert "Found 3 issues" in text
        assert "eval" in text

    def test_get_state_no_checkpoint(self, orch):
        state = orch.get_state("nonexistent")
        assert state is None

    @pytest.mark.asyncio
    async def test_build_prompt_no_context(self, orch):
        """With no context manager, returns just the requirement."""
        state = GlobalState(task_id="t1", requirement="Build API")
        prompt = await orch._build_prompt(state, "planning_agent")
        assert "Build API" in prompt
