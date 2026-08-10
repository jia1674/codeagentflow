"""Unit tests for app.eval.metrics — aggregate_metrics, EvalMetrics, EvalResult."""

from __future__ import annotations

from app.eval.metrics import EvalMetrics, EvalResult, aggregate_metrics


class TestEvalMetrics:
    def test_defaults(self):
        m = EvalMetrics()
        assert m.task_id == ""
        assert m.quality_score == 0
        assert m.agent_confidences == {}
        assert m.test_pass_rate == 0.0
        assert m.lint_issues == 0
        assert m.review_severity == 0.0

    def test_full_init(self):
        m = EvalMetrics(
            task_id="t1",
            quality_score=85,
            agent_confidences={"planning": 0.9},
            test_pass_rate=0.95,
            lint_issues=3,
            review_severity=2.5,
        )
        assert m.task_id == "t1"
        assert m.quality_score == 85
        assert m.lint_issues == 3


class TestEvalResult:
    def test_defaults(self):
        r = EvalResult()
        assert r.task_id == ""
        assert r.overall_score == 0.0
        assert r.passed is False
        assert r.dimensions == {}

    def test_full_init(self):
        r = EvalResult(
            task_id="t1",
            overall_score=88.0,
            passed=True,
            dimensions={"q": 88, "test": 1.0},
        )
        assert r.task_id == "t1"
        assert r.overall_score == 88.0
        assert r.passed is True
        assert r.dimensions["q"] == 88


class TestAggregateMetrics:
    def test_none_state_returns_not_passed(self):
        result = aggregate_metrics(None)
        assert isinstance(result, EvalResult)
        assert result.passed is False
        assert result.overall_score == 0.0

    def test_empty_dict_state(self):
        """Empty dict is falsy → same early-return path as None."""
        result = aggregate_metrics({})
        assert result.passed is False
        assert result.overall_score == 0.0
        # dimensions not populated on early return
        assert result.dimensions == {}

    def test_minimal_state_with_no_score(self):
        """A non-empty dict avoids the falsy early-return."""
        result = aggregate_metrics({"task_id": "t1"})
        assert result.passed is False  # qs=0 < 60
        assert result.overall_score == 0.0
        assert result.dimensions["quality_score"] == 0
        assert result.dimensions["test_pass_rate"] == 1.0  # default when no tests
        assert result.dimensions["lint_issues"] == 0

    def test_high_quality_passes(self):
        state = {
            "task_id": "task-xyz",
            "quality_score": 80,
            "agent_confidences": {"planning": 0.9, "code_dev": 0.85},
            "test_results": [
                {"name": "test_a", "passed": True},
                {"name": "test_b", "passed": True},
            ],
            "lint_results": [],
        }
        result = aggregate_metrics(state)
        assert result.task_id == "task-xyz"
        assert result.overall_score == 80.0
        assert result.passed is True  # qs=80 >= 60 and test_pass_rate=1.0 >= 0.8
        assert result.dimensions["test_pass_rate"] == 1.0
        assert result.dimensions["agent_count"] == 2

    def test_low_test_pass_rate_fails(self):
        state = {
            "quality_score": 75,
            "test_results": [
                {"passed": True},
                {"passed": False},
                {"passed": False},
            ],
        }
        result = aggregate_metrics(state)
        assert result.passed is False  # test_pass_rate = 1/3 ≈ 0.33 < 0.8
        assert result.overall_score == 75.0

    def test_mixed_results_with_pass_rate_80(self):
        """Exactly 80% pass rate should pass (≥ 0.8)."""
        state = {
            "quality_score": 70,
            "test_results": [
                {"passed": True},
                {"passed": True},
                {"passed": True},
                {"passed": True},
                {"passed": False},
            ],
        }
        result = aggregate_metrics(state)
        assert result.dimensions["test_pass_rate"] == 0.8
        # qs=70 >= 60 and test_pass_rate=0.8 >= 0.8 → passed
        assert result.passed is True

    def test_lint_issues_count(self):
        state = {
            "quality_score": 65,
            "test_results": [{"passed": True}],
            "lint_results": ["unused-import", "long-line", "missing-docstring"],
        }
        result = aggregate_metrics(state)
        assert result.dimensions["lint_issues"] == 3

    def test_no_test_results_defaults_to_100_percent(self):
        """When test_results is empty, test_pass_rate defaults to 1.0."""
        state = {
            "quality_score": 61,
            "test_results": [],
        }
        result = aggregate_metrics(state)
        assert result.passed is True  # qs=61 >= 60, rate=1.0 >= 0.8
        assert result.dimensions["test_pass_rate"] == 1.0

    def test_score_boundary_60_passes(self):
        state = {
            "quality_score": 60,
            "test_results": [{"passed": True}],
        }
        result = aggregate_metrics(state)
        assert result.passed is True  # qs=60 >= 60

    def test_score_boundary_59_fails(self):
        state = {
            "quality_score": 59,
            "test_results": [{"passed": True}],
        }
        result = aggregate_metrics(state)
        assert result.passed is False
