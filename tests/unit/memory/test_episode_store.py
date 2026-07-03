from __future__ import annotations

from app.memory.episode_store import EpisodeStore
from app.models.pipeline_episode import PipelineEpisode


class TestEpisodeStoreCreate:
    def test_create_no_db(self):
        """Without a DB session factory, create returns an in-memory episode."""
        store = EpisodeStore(session_factory=None)
        ep = store.create_sync("task_1", "build API")
        assert ep.task_id == "task_1"
        assert ep.requirement == "build API"
        assert ep.status == "running"
        assert ep.episode_id  # auto-generated UUID

    def test_create_with_kwargs(self):
        store = EpisodeStore(session_factory=None)
        ep = store.create_sync(
            "task_2", "fix bug",
            mock_mode="golden",
            project_id="proj_1",
            config_snapshot={"provider": "openai"},
        )
        assert ep.mock_mode == "golden"
        assert ep.project_id == "proj_1"
        assert ep.config_snapshot == {"provider": "openai"}


class TestEpisodeStoreSync:
    """Synchronous helper tests — the create_sync method for no-DB paths."""

    def test_create_sync_always_works(self):
        store = EpisodeStore(session_factory=None)
        ep = store.create_sync("t1", "req")
        assert ep.task_id == "t1"
        assert ep.version == 1

    def test_create_sync_with_version(self):
        store = EpisodeStore(session_factory=None)
        ep = store.create_sync("t2", "req", version=3)
        assert ep.version == 3


class TestToStateDict:
    def test_basic_fields(self):
        store = EpisodeStore(session_factory=None)
        ep = store.create_sync("task_sd", "build a CLI tool", mock_mode="golden")
        d = store.to_state_dict_sync(ep)
        assert d["task_id"] == "task_sd"
        assert d["requirement"] == "build a CLI tool"
        assert d["mock_mode"] == "golden"
        assert d["completed"] is False
        assert d["error"] is None
        assert d["error_info"] is None

    def test_empty_stage_results(self):
        store = EpisodeStore(session_factory=None)
        ep = store.create_sync("t", "r")
        d = store.to_state_dict_sync(ep)
        # All agent outputs should be None
        assert d["planning_output"] is None
        assert d["code_dev_output"] is None
        assert d["unit_test_output"] is None
        assert d["static_scan_output"] is None
        assert d["code_review_output"] is None
        assert d["doc_gen_output"] is None
        assert d["arbitration_report"] is None
        assert d["test_results"] is None
        # Cumulative fields
        assert d["agent_confidences"] == {}
        assert d["node_timings"] == {}
        assert d["fix_count"] == 0
        assert d["quality_score"] == 0
        assert d["package_version"] == 1
        assert d["current_stage"] == "planning"

    def test_reconstruct_planning_output(self):
        """planning_output stored in stage_results should be recovered."""
        ep = PipelineEpisode(task_id="t_plan", requirement="r")
        ep.stage_results = {
            "planning": {
                "planning_output": {"sub_tasks": [{"task_id": "T1"}]},
                "agent_confidences": {"planning_agent": 0.9},
                "current_stage": "planning_done",
                "node_timings": {"planning": 0.5},
            },
        }
        store = EpisodeStore(session_factory=None)
        d = store.to_state_dict_sync(ep)
        assert d["planning_output"] == {"sub_tasks": [{"task_id": "T1"}]}
        assert d["agent_confidences"] == {"planning_agent": 0.9}
        assert d["node_timings"] == {"planning": 0.5}
        assert d["current_stage"] == "planning_done"

    def test_reconstruct_full_pipeline_outputs(self):
        """All agent outputs from a full pipeline run should be recovered."""
        ep = PipelineEpisode(task_id="t_full", requirement="r")
        ep.correction_history = [
            {"round_index": 0, "input_text": "fix bug", "timestamp": "2026-01-01T00:00:00"},
        ]
        ep.quality_score = 85
        ep.package_version = 2
        ep.total_tokens = 5000
        ep.stage_results = {
            "planning": {
                "planning_output": {"sub_tasks": [{"task_id": "T1"}]},
                "agent_confidences": {"planning_agent": 0.9},
                "node_timings": {"planning": 0.5},
                "current_stage": "planning_done",
            },
            "code_dev": {
                "code_dev_output": {"files": [{"path": "main.py", "content": "..."}]},
                "agent_confidences": {"code_dev_agent": 0.85},
                "node_timings": {"code_dev": 1.2},
                "current_stage": "code_dev_done",
            },
            "unit_test": {
                "unit_test_output": {"tests": [{"path": "test_main.py"}]},
                "test_results": {"passed": 5, "failed": 0, "all_passed": True},
                "agent_confidences": {"unit_test_agent": 0.88},
                "node_timings": {"unit_test": 0.8},
                "current_stage": "unit_test_done",
            },
            "static_scan": {
                "static_scan_output": {"issues": []},
                "agent_confidences": {"static_scan_agent": 0.92},
                "node_timings": {"static_scan": 0.3},
            },
            "code_review": {
                "code_review_output": {"reviews": [], "must_fix": []},
                "agent_confidences": {"code_review_agent": 0.87},
                "node_timings": {"code_review": 0.4},
            },
            "arbitration": {
                "arbitration_report": {"level": "pass"},
                "fix_count": 0,
                "node_timings": {"arbitration": 0.2},
                "current_stage": "arbitration_done",
            },
            "correction": {
                "correction_active": False,
                "correction_confirmed": True,
                "correction_input": "确认通过",
                "fix_scope": "full",
                "current_stage": "correction_resolved",
            },
            "doc_package": {
                "doc_gen_output": {"sections": []},
                "delivery_self_check": {"status": "passed", "all_passed": True},
                "quality_score": 85,
                "package_version": 2,
                "package_zip_path": "/exports/task.zip",
                "completed": True,
                "current_stage": "completed",
                "node_timings": {"doc_package": 0.6},
            },
        }

        store = EpisodeStore(session_factory=None)
        d = store.to_state_dict_sync(ep)

        # Agent outputs recovered
        assert d["planning_output"] is not None
        assert d["code_dev_output"] is not None
        assert d["unit_test_output"] is not None
        assert d["test_results"] == {"passed": 5, "failed": 0, "all_passed": True}
        assert d["static_scan_output"] is not None
        assert d["code_review_output"] is not None
        assert d["arbitration_report"] == {"level": "pass"}
        assert d["doc_gen_output"] is not None
        assert d["delivery_self_check"] == {"status": "passed", "all_passed": True}
        assert d["package_zip_path"] == "/exports/task.zip"
        assert d["quality_score"] == 85
        assert d["package_version"] == 2
        assert d["fix_count"] == 0
        assert d["completed"] is True
        assert d["current_stage"] == "completed"

        # Correction fields
        assert len(d["correction_history"]) == 1
        assert d["correction_confirmed"] is True
        assert d["correction_input"] == "确认通过"
        assert d["fix_scope"] == "full"

        # Cumulative fields merged across all nodes
        assert d["agent_confidences"]["planning_agent"] == 0.9
        assert d["agent_confidences"]["code_dev_agent"] == 0.85
        assert d["node_timings"]["planning"] == 0.5
        assert d["node_timings"]["code_dev"] == 1.2
        assert d["node_timings"]["doc_package"] == 0.6
        assert d["token_usage"] == {"total": 5000}

    def test_confidence_merge_later_node_overrides(self):
        """Later nodes override earlier confidence values for the same key."""
        ep = PipelineEpisode(task_id="t", requirement="r")
        ep.stage_results = {
            "planning": {"agent_confidences": {"shared_agent": 0.7, "planning_agent": 0.9}},
            "code_dev": {"agent_confidences": {"shared_agent": 0.8, "code_dev_agent": 0.85}},
        }
        store = EpisodeStore(session_factory=None)
        d = store.to_state_dict_sync(ep)
        # code_dev comes after planning, so its value for shared_agent wins
        assert d["agent_confidences"]["shared_agent"] == 0.8
        assert d["agent_confidences"]["planning_agent"] == 0.9
        assert d["agent_confidences"]["code_dev_agent"] == 0.85

    def test_error_fields_from_episode(self):
        """Error/error_info should come from the episode's top-level columns."""
        ep = PipelineEpisode(task_id="t_err", requirement="r")
        ep.error = "something broke"
        ep.error_info = {"code": "LLM_API_ERROR", "type": "llm"}
        store = EpisodeStore(session_factory=None)
        d = store.to_state_dict_sync(ep)
        assert d["error"] == "something broke"
        assert d["error_info"] == {"code": "LLM_API_ERROR", "type": "llm"}

    def test_delivered_episode_completed_true(self):
        ep = PipelineEpisode(task_id="t", requirement="r", delivered=True)
        store = EpisodeStore(session_factory=None)
        d = store.to_state_dict_sync(ep)
        assert d["completed"] is True

    def test_correction_active_from_stage_results(self):
        ep = PipelineEpisode(task_id="t", requirement="r")
        ep.stage_results = {
            "correction": {"correction_active": True, "current_stage": "correction_waiting"},
        }
        store = EpisodeStore(session_factory=None)
        d = store.to_state_dict_sync(ep)
        assert d["correction_active"] is True
        assert d["current_stage"] == "correction_waiting"
