"""Quality metrics aggregation from pipeline outputs.

Full RAGAS integration (FP-016) deferred to V2 per DELIVERY_PACKAGE.md ADR.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class EvalMetrics:
    """Raw metrics extracted from a pipeline run's output state."""

    task_id: str = ""
    quality_score: int = 0
    agent_confidences: dict = field(default_factory=dict)
    test_pass_rate: float = 0.0
    lint_issues: int = 0
    review_severity: float = 0.0


@dataclass
class EvalResult:
    """Aggregated evaluation result."""

    task_id: str = ""
    overall_score: float = 0.0
    passed: bool = False
    dimensions: dict = field(default_factory=dict)


def aggregate_metrics(state: dict | None) -> EvalResult:
    """Aggregate quality metrics from a pipeline output state dict.

    Args:
        state: Pipeline state dictionary (GlobalState.to_dict() or equivalent).

    Returns:
        EvalResult with overall score and pass/fail determination.
    """
    if not state:
        return EvalResult(passed=False)

    qs = state.get("quality_score", 0)
    confidences = state.get("agent_confidences", {})
    test_results = state.get("test_results", [])
    lint_results = state.get("lint_results", [])

    test_pass_rate = 1.0
    if test_results:
        passed_count = sum(1 for t in test_results if t.get("passed", False))
        test_pass_rate = passed_count / len(test_results)

    return EvalResult(
        task_id=state.get("task_id", ""),
        overall_score=float(qs),
        passed=qs >= 60 and test_pass_rate >= 0.8,
        dimensions={
            "quality_score": qs,
            "test_pass_rate": test_pass_rate,
            "lint_issues": len(lint_results),
            "agent_count": len(confidences),
        },
    )
