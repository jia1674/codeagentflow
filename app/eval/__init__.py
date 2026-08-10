"""Evaluation framework — RAGAS + LLM-as-judge (FP-016 → V2).

Current: lightweight quality metrics aggregation from pipeline outputs.
Full RAGAS integration deferred per DELIVERY_PACKAGE.md ADR.
"""

from app.eval.metrics import EvalMetrics, EvalResult, aggregate_metrics

__all__ = ["EvalMetrics", "EvalResult", "aggregate_metrics"]
