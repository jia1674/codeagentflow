from __future__ import annotations

import pytest

from app.agents.arbitration import (
    HEAVY_THRESHOLD,
    MILD_THRESHOLD,
    TRUST_WINDOW,
    ArbitrationAgent,
    ArbitrationEngine,
    Conflict,
    ConflictReport,
    ConflictType,
    RouteAction,
    TrustScore,
)
from app.agents.base import AgentOutput


class TestTrustScore:
    def test_default_values(self):
        ts = TrustScore("code_dev_agent")
        assert ts.agent_role == "code_dev_agent"
        assert ts.recent_success_rate == 0.65
        assert ts.total_executions == 0
        assert ts.decay_factor == 1.0

    def test_record_success_improves_rate(self):
        ts = TrustScore("code_dev_agent")
        assert ts.recent_success_rate == 0.65
        ts.record_result(True)
        assert ts.recent_success_rate > 0.65
        assert ts.total_executions == 1

    def test_record_failure_reduces_rate(self):
        ts = TrustScore("code_dev_agent")
        ts.record_result(False)
        assert ts.recent_success_rate < 0.65
        assert ts.total_executions == 1

    def test_effective_trust_decay(self):
        """Time-based decay: recent failures hurt more than old ones."""
        import time as _time

        ts = TrustScore("code_dev_agent")
        assert ts.effective_trust() == 0.65  # initial trust from config

        # All-success history — no failures → full trust, no time decay
        for _ in range(10):
            ts.record_result(True)
        assert ts.effective_trust() > 0.9  # near 1.0

        # Record a failure "6 hours ago" — significant penalty
        ts.record_result(False)
        ts.last_failure_time = _time.time() - 3600 * 6
        recent_decayed = ts.effective_trust()
        assert recent_decayed < ts.recent_success_rate  # penalty applied

        # Same agent with a failure "14 days ago" — penalty nearly gone
        ts.last_failure_time = _time.time() - 86400 * 14
        old_decayed = ts.effective_trust()
        assert old_decayed > recent_decayed  # older failure hurts less
        assert old_decayed >= ts.recent_success_rate * 0.95  # near full recovery

    def test_recent_success_rate_bounded(self):
        ts = TrustScore("code_dev_agent")
        for _ in range(100):
            ts.record_result(True)
        assert 0 <= ts.recent_success_rate <= 1.0

    def test_window_weighted_average(self):
        ts = TrustScore("code_dev_agent")
        # 5 successes → rate should approach 1.0
        for _ in range(5):
            ts.record_result(True)
        assert ts.recent_success_rate > 0.85

        # then a failure → should drop but not to 0
        ts.record_result(False)
        assert 0.7 < ts.recent_success_rate < 1.0


class TestConflict:
    def test_to_dict(self):
        c = Conflict(
            type="test_failure",
            severity=0.6,
            involved_roles=["unit_test", "code_dev"],
            weighted_score=0.48,
            detail="3/5 tests failed",
            evidence={"failed": ["t1", "t2"]},
        )
        d = c.to_dict()
        assert d["type"] == "test_failure"
        assert d["severity"] == 0.6
        assert d["evidence"]["failed"] == ["t1", "t2"]

    def test_default_values(self):
        c = Conflict(type="sandbox_error", severity=0.5)
        assert c.involved_roles == []
        assert c.weighted_score == 0.0
        assert c.detail == ""
        assert c.evidence == {}


class TestConflictReport:
    def test_is_pass(self):
        r = ConflictReport(next_action=RouteAction.PASS.value)
        assert r.is_pass
        assert not r.is_fix_once
        assert not r.is_hitl

    def test_is_fix_once(self):
        r = ConflictReport(next_action=RouteAction.FIX_ONCE.value)
        assert r.is_fix_once
        assert not r.is_pass
        assert not r.is_hitl

    def test_is_hitl(self):
        r = ConflictReport(next_action=RouteAction.HITL.value)
        assert r.is_hitl
        assert not r.is_pass
        assert not r.is_fix_once

    def test_to_dict(self):
        r = ConflictReport(
            task_id="task_001",
            conflicts=[Conflict(type="test", severity=0.3)],
            total_severity=0.3,
            level="mild",
            next_action="fix_once",
            agent_trust_snapshot={"code_dev": {"rate": 0.8}},
        )
        d = r.to_dict()
        assert d["task_id"] == "task_001"
        assert len(d["conflicts"]) == 1
        assert d["total_severity"] == 0.3


class TestArbitrationEngine:
    @pytest.fixture
    def engine(self):
        return ArbitrationEngine()

    @pytest.fixture
    def trust_scores(self):
        return {
            "planning_agent": TrustScore("planning_agent", recent_success_rate=0.85),
            "code_dev_agent": TrustScore("code_dev_agent", recent_success_rate=0.80),
            "unit_test_agent": TrustScore("unit_test_agent", recent_success_rate=0.90),
            "static_scan_agent": TrustScore("static_scan_agent", recent_success_rate=1.0),
            "code_review_agent": TrustScore("code_review_agent", recent_success_rate=0.75),
        }

    def _make_output(self, role: str, content: dict, confidence: float = 0.8):
        return AgentOutput(agent_role=role, output_content=content, confidence=confidence, raw_json=content)

    def test_clean_outputs_pass(self, engine, trust_scores):
        outputs = [
            self._make_output("code_dev_agent", {"files": [{"path": "x.py", "content": "def f(): pass"}]}, 0.85),
            self._make_output("unit_test_agent", {"tests": [], "coverage_estimate": 0.9}, 0.9),
            self._make_output("static_scan_agent", {"issues": [], "high_severity_count": 0}, 0.95),
            self._make_output("code_review_agent", {"reviews": [], "must_fix": [], "overall_score": 8.5}, 0.8),
        ]
        report = engine.detect(outputs, trust_scores, "test requirement", "task_001")
        assert report.is_pass
        assert report.total_severity < MILD_THRESHOLD

    def test_low_coverage_triggers_conflict(self, engine, trust_scores):
        outputs = [
            self._make_output("code_dev_agent", {"files": [{"path": "x.py", "content": "def f(): pass"}]}, 0.8),
            self._make_output("unit_test_agent", {"tests": [], "coverage_estimate": 0.2}, 0.5),
            self._make_output("static_scan_agent", {"issues": [], "high_severity_count": 0}, 0.95),
            self._make_output("code_review_agent", {"reviews": [], "must_fix": [], "overall_score": 7.0}, 0.7),
        ]
        report = engine.detect(outputs, trust_scores, "test requirement", "task_002")
        assert report.total_severity >= MILD_THRESHOLD

    def test_high_severity_vulns_escalate(self, engine, trust_scores):
        issues = [{"severity": "high", "file": "x.py", "line": i, "rule": "S101", "message": "eval used"} for i in range(5)]
        outputs = [
            self._make_output("code_dev_agent", {"files": [{"path": "x.py", "content": "eval('x')"}]}, 0.3),
            self._make_output("unit_test_agent", {"tests": [], "coverage_estimate": 0.9}, 0.9),
            self._make_output("static_scan_agent", {"issues": issues, "high_severity_count": 5}, 0.95),
            self._make_output("code_review_agent", {"reviews": [], "must_fix": [], "overall_score": 7.0}, 0.7),
        ]
        report = engine.detect(outputs, trust_scores, "test requirement", "task_003")
        assert report.total_severity > MILD_THRESHOLD
        has_vuln = any(c.type == ConflictType.HIGH_SEVERITY_VULN for c in report.conflicts)
        assert has_vuln

    def test_must_fix_unresolved_conflict(self, engine, trust_scores):
        outputs = [
            self._make_output("code_dev_agent", {"files": [{"path": "x.py", "content": "def f(): pass"}]}, 0.8),
            self._make_output("unit_test_agent", {"tests": [], "coverage_estimate": 0.9}, 0.9),
            self._make_output("static_scan_agent", {"issues": [], "high_severity_count": 0}, 0.95),
            self._make_output("code_review_agent", {
                "reviews": [],
                "must_fix": [
                    {"file": "x.py", "reason": "SQL injection risk"},
                    {"file": "y.py", "reason": "Missing auth check"},
                ],
                "overall_score": 5.0,
            }, 0.8),
        ]
        report = engine.detect(outputs, trust_scores, "test requirement", "task_004")
        assert report.total_severity >= MILD_THRESHOLD

    def test_deadlock_detection(self, engine, trust_scores):
        outputs = [
            self._make_output("code_dev_agent", {"files": []}, 0.3),
            self._make_output("unit_test_agent", {"tests": [], "coverage_estimate": 0.2}, 0.3),
            self._make_output("static_scan_agent", {"issues": [], "high_severity_count": 0}, 0.95),
            self._make_output("code_review_agent", {"reviews": [], "must_fix": [], "overall_score": 7.0}, 0.7),
        ]
        # First run — no deadlock yet
        report1 = engine.detect(outputs, trust_scores, "test requirement", "task_dl")
        has_dl1 = any(c.type == ConflictType.DEADLOCK for c in report1.conflicts)
        assert not has_dl1

        # Second run — same conflicts, should trigger deadlock
        report2 = engine.detect(outputs, trust_scores, "test requirement", "task_dl")
        has_dl2 = any(c.type == ConflictType.DEADLOCK for c in report2.conflicts)
        assert has_dl2

    def test_clear_deadlock_history(self, engine, trust_scores):
        outputs = [
            self._make_output("code_dev_agent", {"files": []}, 0.3),
            self._make_output("unit_test_agent", {"tests": [], "coverage_estimate": 0.2}, 0.3),
            self._make_output("static_scan_agent", {"issues": [], "high_severity_count": 0}, 0.95),
            self._make_output("code_review_agent", {"reviews": [], "must_fix": [], "overall_score": 7.0}, 0.7),
        ]
        engine.detect(outputs, trust_scores, "test requirement", "task_A")
        report = engine.detect(outputs, trust_scores, "test requirement", "task_A")
        assert any(c.type == ConflictType.DEADLOCK for c in report.conflicts)

        engine.clear_deadlock_history("task_A")
        report3 = engine.detect(outputs, trust_scores, "test requirement", "task_A")
        assert not any(c.type == ConflictType.DEADLOCK for c in report3.conflicts)

    def test_weighted_scoring_with_trust(self, engine, trust_scores):
        # Low-confidence code_dev with LOW trust → heavier weighted score
        low_trust = {
            "code_dev_agent": TrustScore("code_dev_agent", recent_success_rate=0.3),
            "unit_test_agent": TrustScore("unit_test_agent", recent_success_rate=0.9),
            "static_scan_agent": TrustScore("static_scan_agent", recent_success_rate=1.0),
            "code_review_agent": TrustScore("code_review_agent", recent_success_rate=0.75),
        }
        outputs = [
            self._make_output("code_dev_agent", {"files": []}, 0.2),
            self._make_output("unit_test_agent", {"tests": [], "coverage_estimate": 0.2}, 0.3),
            self._make_output("static_scan_agent", {"issues": [], "high_severity_count": 0}, 0.95),
            self._make_output("code_review_agent", {"reviews": [], "must_fix": [{"file": "x.py", "reason": "bug"}], "overall_score": 5.0}, 0.8),
        ]

        report_low = engine.detect(outputs, low_trust, "test requirement", "task_low")
        report_high = engine.detect(outputs, trust_scores, "test requirement", "task_high")

        # High-trust agents amplify their signals (confidence × trust)
        # Low-confidence warning from a trusted agent = stronger conflict signal
        low_sev = report_low.total_severity
        high_sev = report_high.total_severity
        assert high_sev > low_sev, f"High trust should amplify signal ({high_sev}) vs low trust ({low_sev})"

    def test_sandbox_error_detection(self, engine, trust_scores):
        outputs = [
            self._make_output("code_dev_agent", {
                "files": [],
                "sandbox_error": "ImportError: No module named 'fastapi'",
            }, 0.5),
            self._make_output("unit_test_agent", {"tests": [], "coverage_estimate": 0.8}, 0.8),
            self._make_output("static_scan_agent", {"issues": [], "high_severity_count": 0}, 0.95),
            self._make_output("code_review_agent", {"reviews": [], "must_fix": [], "overall_score": 7.0}, 0.7),
        ]
        report = engine.detect(outputs, trust_scores, "test requirement", "task_se")
        assert any(c.type == ConflictType.SANDBOX_ERROR for c in report.conflicts)
        assert report.total_severity >= MILD_THRESHOLD

    def test_no_outputs_empty_report(self, engine, trust_scores):
        report = engine.detect([], trust_scores, "test requirement", "task_empty")
        # All critical agents missing → EMPTY_OUTPUT → HITL
        assert report.is_hitl
        assert any(c.type == ConflictType.EMPTY_OUTPUT for c in report.conflicts)

    def test_no_outputs_with_empty_dicts(self, engine, trust_scores):
        """Empty {} outputs from agents trigger EMPTY_OUTPUT → at least mild conflict."""
        outputs = [
            AgentOutput(agent_role="code_dev_agent", output_content={}, raw_json={}, confidence=0.5),
            AgentOutput(agent_role="unit_test_agent", output_content={}, raw_json={}, confidence=0.5),
            AgentOutput(agent_role="static_scan_agent", output_content={}, raw_json={}, confidence=0.5),
            AgentOutput(agent_role="code_review_agent", output_content={}, raw_json={}, confidence=0.5),
        ]
        report = engine.detect(outputs, trust_scores, "test", "task_empty2")
        assert report.total_severity >= MILD_THRESHOLD
        assert any(c.type == ConflictType.EMPTY_OUTPUT for c in report.conflicts)

    def test_threshold_constants(self):
        assert 0 < MILD_THRESHOLD < HEAVY_THRESHOLD < 1.0
        assert TRUST_WINDOW == 5

    def test_route_enum_values(self):
        assert RouteAction.PASS.value == "pass"
        assert RouteAction.FIX_ONCE.value == "fix_once"
        assert RouteAction.HITL.value == "hitl"


class TestArbitrationAgent:
    def test_init(self):
        agent = ArbitrationAgent()
        assert agent.role == "arbitration_agent"
        assert agent.engine is not None

    def test_record_arbitration_pass(self):
        agent = ArbitrationAgent()
        ts = {
            "code_dev_agent": TrustScore("code_dev_agent"),
        }
        report = ConflictReport(next_action=RouteAction.PASS.value)
        agent.record_arbitration_result(ts, report)
        assert ts["code_dev_agent"].recent_success_rate > 0.65

    def test_record_arbitration_hitl(self):
        agent = ArbitrationAgent()
        ts = {
            "code_dev_agent": TrustScore("code_dev_agent"),
        }
        report = ConflictReport(
            next_action=RouteAction.HITL.value,
            conflicts=[Conflict(type="test_failure", severity=0.8, involved_roles=["code_dev_agent"])],
        )
        agent.record_arbitration_result(ts, report)
        # code_dev is involved in the conflict → trust goes down
        assert ts["code_dev_agent"].recent_success_rate < 0.65

    def test_record_arbitration_hitl_uninvolved_improves(self):
        agent = ArbitrationAgent()
        ts = {
            "code_dev_agent": TrustScore("code_dev_agent"),
        }
        report = ConflictReport(
            next_action=RouteAction.HITL.value,
            conflicts=[Conflict(type="test_failure", severity=0.8, involved_roles=["unit_test_agent"])],
        )
        agent.record_arbitration_result(ts, report)
        # code_dev NOT involved → trust improved
        assert ts["code_dev_agent"].recent_success_rate > 0.65

    def test_clear_history(self):
        agent = ArbitrationAgent()
        agent.engine._deadlock_history = {"task_x:test": 2}
        agent.clear_history("task_x")
        assert "task_x:test" not in agent.engine._deadlock_history
