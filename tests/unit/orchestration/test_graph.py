from __future__ import annotations

import pytest

from app.agents.base import AgentOutput
from app.delivery.inspectors import extract_imports
from app.delivery.quality import quality_gate
from app.delivery.self_check import run_delivery_self_check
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
from app.orchestration.nodes import execute_agent_with_retry
from app.orchestration.nodes.correction import (
    _parse_correction_instruction,
    _resolve_correction_instruction,
)
from app.runners.formatters import (
    collect_outputs,
    fmt_code,
    fmt_plan,
    fmt_scan,
)
from app.orchestration.state import (
    CorrectionInstruction,
    CorrectionRecord,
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
        # Per-mode caches are cleared by reset() so a mode-switched
        # build() regenerates. Checkpointer is NOT reset — task states
        # are isolated by thread_id.
        assert g1 is not g2

    def test_trust_scores_initialized(self, orch):
        assert "planning_agent" in orch.trust_scores
        assert "code_dev_agent" in orch.trust_scores
        assert "unit_test_agent" in orch.trust_scores
        assert "doc_package_agent" in orch.trust_scores
        assert "clarify_agent" in orch.trust_scores
        assert len(orch.trust_scores) == 7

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

    def test_routing_security_goes_to_static_scan(self, orch):
        state = GlobalState(
            correction_confirmed=False,
            fix_scope=FixScope.FULL,
            correction_instruction=CorrectionInstruction(fix_type=FixType.SECURITY),
        )
        result = orch._route_correction(state)
        assert result == "to_static_scan"

    def test_routing_logic_goes_to_code_dev(self, orch):
        state = GlobalState(
            correction_confirmed=False,
            fix_scope=FixScope.FULL,
            correction_instruction=CorrectionInstruction(fix_type=FixType.LOGIC),
        )
        result = orch._route_correction(state)
        assert result == "to_code_dev"

    def test_routing_style_goes_to_code_review(self, orch):
        state = GlobalState(
            correction_confirmed=False,
            fix_scope=FixScope.FULL,
            correction_instruction=CorrectionInstruction(fix_type=FixType.STYLE),
        )
        result = orch._route_correction(state)
        assert result == "to_code_review"

    def test_routing_test_only_overrides_fix_type(self, orch):
        state = GlobalState(
            correction_confirmed=False,
            fix_scope=FixScope.TEST_ONLY,
            correction_instruction=CorrectionInstruction(fix_type=FixType.LOGIC),
        )
        result = orch._route_correction(state)
        assert result == "to_unit_test"

    def test_parse_correction_instruction_security_keyword(self, orch):
        instr = _parse_correction_instruction("修复 SQL 注入漏洞，添加参数校验")
        assert instr.fix_type == FixType.SECURITY

    def test_parse_correction_instruction_coverage_keyword(self, orch):
        instr = _parse_correction_instruction("增加单元测试覆盖率，补充边界条件")
        assert instr.fix_type == FixType.COVERAGE

    def test_parse_correction_instruction_logic_keyword(self, orch):
        instr = _parse_correction_instruction("修复登录流程中的逻辑错误")
        assert instr.fix_type == FixType.LOGIC

    def test_parse_correction_instruction_performance_keyword(self, orch):
        instr = _parse_correction_instruction("优化数据库查询效率，减少响应时间")
        assert instr.fix_type == FixType.PERFORMANCE

    def test_parse_correction_instruction_json_input(self, orch):
        instr = _parse_correction_instruction(
            '{"fix_type": "logic", "instruction": "fix loop condition", "priority": "high"}'
        )
        assert instr.fix_type == FixType.LOGIC
        assert instr.instruction == "fix loop condition"
        assert instr.priority == "high"

    def test_resolve_correction_instruction_preserves_explicit_fields(self, orch):
        state = GlobalState(
            correction_input="补充说明",
            correction_instruction=CorrectionInstruction(
                fix_type=FixType.STYLE,
                instruction="explicit style fix",
                priority="high",
            ),
            fix_scope=FixScope.DOC_ONLY,
        )
        instr = _resolve_correction_instruction(state)
        assert instr.fix_type == FixType.STYLE
        assert instr.fix_scope == FixScope.DOC_ONLY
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
        assert "失败证据" in note_scan
        assert "修改边界" in note_scan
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

    def test_format_correction_note_includes_structured_evidence(self, orch):
        instr = CorrectionInstruction(fix_type=FixType.LOGIC, instruction="修复登录失败")
        state = GlobalState(
            correction_input="修复登录失败",
            correction_instruction=instr,
            test_results={"passed": 2, "failed": 1, "errors": 0, "total": 3, "failures": ["AssertionError: token missing"]},
            code_review_output={"must_fix": [{"file": "backend/auth.py", "line": 42, "level": "high", "reason": "未校验 token"}]},
            arbitration_report={"level": "mild", "next_action": "fix_once", "total_severity": 0.4, "suggested_fix": "修复 token 校验"},
            correction_history=[
                CorrectionRecord(round_index=0, input_text="上一轮修复", diff_summary="代码文件未变化"),
            ],
        )
        note = orch._format_correction_note(state, "code_dev_agent")
        assert "pytest 失败" in note
        assert "评审必改" in note
        assert "仲裁建议" in note
        assert "上一轮修复" in note
        assert "files=[{path, content}]" in note

    def test_force_hitl_for_stalled_correction(self, orch):
        from app.agents.arbitration import ConflictReport

        report = ConflictReport(task_id="t1")
        orch._force_hitl_for_stalled_correction(report)
        assert report.next_action == "hitl"
        assert report.level == "heavy"
        assert report.total_severity >= 0.9
        assert report.conflicts[0].type == "deadlock"

    def test_correction_evidence_prioritizes_tests_and_contract_errors(self, orch):
        state = GlobalState(
            correction_input="修复失败",
            correction_instruction=CorrectionInstruction(fix_type=FixType.LOGIC),
            test_results={"passed": 0, "failed": 1, "errors": 0, "total": 1, "failures": ["assert status == 200"]},
            code_dev_output={"contract_errors": ["files: Field required"]},
            static_scan_output={"issues": [{"severity": "critical", "rule": "S101", "file": "x.py", "line": 1, "message": "eval"}]},
            code_review_output={"must_fix": [{"file": "x.py", "line": 2, "level": "high", "reason": "bad"}]},
            arbitration_report={"suggested_fix": "修复 x.py"},
        )
        note = orch._format_correction_note(state, "code_dev_agent")
        test_idx = note.index("pytest 失败")
        contract_idx = note.index("契约错误")
        scan_idx = note.index("扫描[critical")
        review_idx = note.index("评审必改")
        arbitration_idx = note.index("仲裁建议")
        assert test_idx < contract_idx < scan_idx < review_idx < arbitration_idx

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
        outputs = collect_outputs(state)
        assert outputs == []

    def test_collect_outputs_partial(self, orch):
        state = GlobalState(
            planning_output={"sub_tasks": [{"phase": "编码", "description": "test"}]},
            code_dev_output={"files": [{"path": "x.py", "content": "def f(): pass"}]},
            agent_confidences={"planning_agent": 0.9, "code_dev_agent": 0.85},
        )
        outputs = collect_outputs(state)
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
        outputs = collect_outputs(state)
        assert len(outputs) == 5

    def test_fmt_plan(self, orch):
        state = GlobalState(planning_output={
            "sub_tasks": [
                {"phase": "编码", "description": "Implement API", "acceptance": "Passes tests"},
                {"phase": "测试", "description": "Write tests", "acceptance": "90% coverage"},
            ]
        })
        text = fmt_plan(state)
        assert "Implement API" in text
        assert "Write tests" in text

    def test_fmt_code(self, orch):
        state = GlobalState(code_dev_output={
            "files": [
                {"path": "app/api.py", "content": "from fastapi import FastAPI"},
                {"path": "app/models.py", "content": "class User:\n    pass"},
            ]
        })
        text = fmt_code(state)
        assert "app/api.py" in text
        assert "FastAPI" in text

    def test_fmt_scan(self, orch):
        state = GlobalState(static_scan_output={
            "summary": "Found 3 issues",
            "issues": [
                {"severity": "high", "file": "x.py", "line": 10, "message": "Use of eval"},
            ]
        })
        text = fmt_scan(state)
        assert "Found 3 issues" in text
        assert "eval" in text

    def test_extract_imports_ignores_local_packages(self, orch):
        imports = extract_imports([
            {"path": "app/services/user.py", "content": "from app.models.user import User\nimport fastapi\n"},
            {"path": "app/models/user.py", "content": "class User:\n    pass\n"},
        ])
        assert imports == ["fastapi"]

    def test_delivery_self_check_passes_for_valid_artifacts(self, orch):
        code_files = [
            {"path": "app/__init__.py", "content": ""},
            {"path": "app/math_utils.py", "content": "def add(a, b):\n    return a + b\n"},
        ]
        test_files = [
            {"path": "tests/test_math_utils.py", "content": "from app.math_utils import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"},
        ]
        result = run_delivery_self_check(code_files, test_files, [])
        assert result["status"] == "passed"
        assert result["import_check"]["passed"] is True
        assert result["pytest_collect"]["passed"] is True
        assert result["pytest_collect"]["collected"] == 1

    def test_delivery_self_check_fails_on_import_error(self, orch):
        code_files = [
            {"path": "app/broken.py", "content": "import missing_delivery_dependency\n\nVALUE = 1\n"},
        ]
        result = run_delivery_self_check(code_files, [], ["missing_delivery_dependency"])
        assert result["status"] == "failed"
        assert result["import_check"]["passed"] is False
        assert any("missing_delivery_dependency" in issue for issue in result["issues"])

    def test_quality_gate_includes_delivery_self_check(self, orch):
        state = GlobalState(
            code_dev_output={"files": [{"path": "app/main.py", "content": "def main(): pass"}]},
            unit_test_output={"tests": [{"path": "tests/test_main.py", "content": "def test_main(): pass"}]},
            static_scan_output={"issues": []},
        )
        report, score = quality_gate(
            {"sections": [
                {"title": "README", "content": "x" * 220},
                {"title": "API", "content": "y" * 120},
                {"title": "ADVANCED", "content": "z" * 120},
            ]},
            [],
            [],
            state,
            {"status": "failed", "issues": ["import failed"]},
        )
        assert "交付自检" in report
        assert score < 100

    def test_get_state_no_checkpoint(self, orch):
        state = orch.get_state("nonexistent")
        assert state is None

    @pytest.mark.asyncio
    async def test_build_prompt_no_context(self, orch):
        """With no context manager, returns just the requirement."""
        state = GlobalState(task_id="t1", requirement="Build API")
        prompt = await orch._build_prompt(state, "planning_agent")
        assert "Build API" in prompt

    @pytest.mark.asyncio
    async def test_execute_agent_retries_on_self_check_failure(self, orch):
        class FlakyAgent:
            role = "code_dev_agent"

            def __init__(self):
                self.prompts = []

            async def execute(self, task_id, task_requirement, prompt):
                self.prompts.append(prompt)
                if len(self.prompts) == 1:
                    return AgentOutput(
                        agent_role=self.role,
                        output_content={},
                        confidence=0.7,
                        raw_json={"files": [{"path": "app/main.py", "content": "def add(a: int, b: int) -> int:\n    raise NotImplementedError\n"}]},
                    )
                return AgentOutput(
                    agent_role=self.role,
                    output_content={},
                    confidence=0.9,
                    raw_json={"files": [{"path": "app/main.py", "content": "def add(a: int, b: int) -> int:\n    return a + b\n"}]},
                )

        agent = FlakyAgent()
        output = await execute_agent_with_retry(agent, "t1", "Build API", "base prompt", "code_dev", max_retries=2)
        assert output.raw_json["files"][0]["path"] == "app/main.py"
        assert len(agent.prompts) == 2
        assert "Agent 输出自检反馈" in agent.prompts[1]
        assert "占位实现" in agent.prompts[1]

    @pytest.mark.asyncio
    async def test_get_or_recover_state_no_checkpoint_no_episode(self, orch):
        """Without MemorySaver or episode store, returns None."""
        state = await orch.get_or_recover_state("nonexistent")
        assert state is None

    @pytest.mark.asyncio
    async def test_recover_from_episode_no_store(self, orch):
        """Without an episode store, recovery returns None."""
        result = await orch._recover_from_episode("any_task")
        assert result is None

    @pytest.mark.asyncio
    async def test_resume_no_checkpoint_no_episode(self, orch):
        """Without MemorySaver or episode, resume raises RuntimeError."""
        with pytest.raises(RuntimeError, match="No checkpoint or episode found"):
            await orch.resume("nonexistent_task", correction_input="fix", confirmed=False)
