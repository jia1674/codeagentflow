"""Batch executor — runs multiple test cases concurrently through the pipeline.

Uses asyncio.Semaphore for concurrency control and asyncio.Queue for
result collection. Each case gets an isolated orchestrator instance to
prevent state contamination.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.models.harness_case import HarnessTestCase

logger = logging.getLogger(__name__)


@dataclass
class BatchConfig:
    """Configuration for a batch run."""
    concurrency: int = 10          # max parallel pipeline runs
    mock_mode: str = "golden"      # default to mock for batch — real LLM too slow/expensive
    tdd_mode: bool = False
    timeout_per_case: int = 300    # seconds per case
    fail_fast: bool = False        # stop on first failure


@dataclass
class CaseResult:
    """Result of a single test case execution."""
    case_id: str = ""
    case_name: str = ""
    status: str = "pending"        # pending | running | completed | failed | timeout
    error: str | None = None
    test_results: dict | None = None
    quality_score: int = 0
    agent_confidences: dict | None = None
    token_usage: dict | None = None
    duration_ms: float = 0.0
    completed: bool = False
    sandbox_metrics: dict | None = None


@dataclass
class BatchReport:
    """Aggregated report for a batch run."""
    batch_id: str = ""
    status: str = "pending"
    total_cases: int = 0
    completed_cases: int = 0
    failed_cases: int = 0
    pass_rate: float = 0.0
    avg_quality_score: float = 0.0
    avg_token_cost: float = 0.0
    avg_duration_ms: float = 0.0
    results: list[CaseResult] = field(default_factory=list)
    started_at: str = ""
    completed_at: str = ""


class BatchExecutor:
    """Runs a batch of test cases through the pipeline concurrently.

    Each case creates a fresh orchestrator instance via *orchestrator_factory*
    and runs with a unique ``thread_id`` to keep LangGraph checkpointers isolated.
    """

    def __init__(self, orchestrator_factory, db_session_factory=None):
        self._orchestrator_factory = orchestrator_factory
        self._db = db_session_factory
        self._active_batches: dict[str, BatchReport] = {}

    async def run_batch(
        self,
        batch_id: str,
        cases: list[HarnessTestCase],
        config: BatchConfig | None = None,
    ) -> BatchReport:
        """Execute all cases with controlled concurrency and collect results."""
        if config is None:
            config = BatchConfig()

        report = BatchReport(
            batch_id=batch_id,
            total_cases=len(cases),
            status="running",
            started_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
        )
        self._active_batches[batch_id] = report

        sem = asyncio.Semaphore(config.concurrency)
        results: list[CaseResult | None] = [None] * len(cases)

        async def run_one(index: int, case: HarnessTestCase) -> tuple[int, CaseResult]:
            result = CaseResult(case_id=case.case_id, case_name=case.case_name)
            async with sem:
                result.status = "running"
                t0 = time.time()
                try:
                    orchestrator = self._orchestrator_factory()
                    state = await asyncio.wait_for(
                        orchestrator.run(
                            task_id=f"{batch_id}_{case.case_id}",
                            requirement=case.raw_requirement or "",
                            config_override={
                                "provider": case.model_switch,
                                "enable_context_compress": case.enable_context_compress,
                                "enable_rag": case.enable_rag,
                            } if case.model_switch else None,
                            mock_mode=config.mock_mode,
                            tdd_mode=config.tdd_mode,
                            enable_harness=True,
                        ),
                        timeout=config.timeout_per_case,
                    )
                    result.duration_ms = (time.time() - t0) * 1000
                    result.test_results = state.test_results
                    result.quality_score = state.quality_score
                    result.agent_confidences = dict(state.agent_confidences)
                    result.token_usage = dict(state.token_usage)
                    result.completed = state.completed
                    result.status = "completed" if not state.error else "failed"
                    result.error = state.error

                    report.completed_cases += 1
                    if result.status == "failed":
                        report.failed_cases += 1
                except asyncio.TimeoutError:
                    result.duration_ms = (time.time() - t0) * 1000
                    result.status = "timeout"
                    result.error = f"Timed out after {config.timeout_per_case}s"
                    report.failed_cases += 1
                    report.completed_cases += 1
                except Exception as exc:
                    result.duration_ms = (time.time() - t0) * 1000
                    result.status = "failed"
                    result.error = str(exc)
                    report.failed_cases += 1
                    report.completed_cases += 1

                return index, result

        # Launch all tasks concurrently (Semaphore limits actual parallelism)
        tasks = [
            asyncio.create_task(run_one(i, case))
            for i, case in enumerate(cases)
        ]

        # Collect results as they complete — O(1) placement via index
        for task in asyncio.as_completed(tasks):
            try:
                idx, result = await task
                results[idx] = result
            except Exception as exc:
                logger.error(f"Batch {batch_id}: unexpected task error: {exc}")

        # Filter out None (shouldn't happen but guard)
        valid_results = [r for r in results if r is not None]

        # Aggregate report
        report.results = valid_results
        report.completed_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        report.status = "completed"

        # Compute aggregates
        total = len(valid_results)
        if total > 0:
            passed = sum(1 for r in valid_results if r.status == "completed" and not r.error)
            report.pass_rate = round(passed / total, 4)
            report.avg_quality_score = round(
                sum(r.quality_score for r in valid_results) / total, 1
            )
            report.avg_token_cost = float(
                sum((r.token_usage or {}).get("total", 0) for r in valid_results) / total
            )
            report.avg_duration_ms = round(
                sum(r.duration_ms for r in valid_results) / total, 0
            )

        self._active_batches[batch_id] = report

        # Persist to DB if available
        await self._persist_report(batch_id, report)

        return report

    def get_status(self, batch_id: str) -> BatchReport | None:
        """Get live status of a running or completed batch."""
        return self._active_batches.get(batch_id)

    async def _persist_report(self, batch_id: str, report: BatchReport):
        """Write batch report to DB asynchronously (fire-and-forget)."""
        if not self._db:
            return
        try:
            from app.models.harness_batch import HarnessTestBatch
            from app.models.harness_report import HarnessReport

            async with self._db() as db:
                # Update batch record
                from sqlalchemy import select
                batch = await db.scalar(
                    select(HarnessTestBatch).where(HarnessTestBatch.batch_id == batch_id)
                )
                if batch:
                    batch.status = report.status
                    batch.completed_at = (
                        __import__("datetime").datetime.fromisoformat(report.completed_at)
                        if report.completed_at else None
                    )

                # Create report record
                report_row = HarnessReport(
                    batch_id=batch_id,
                    pass_rate=report.pass_rate,
                    avg_token_cost=report.avg_token_cost,
                    case_results={
                        "items": [
                            {
                                "case_id": r.case_id,
                                "case_name": r.case_name,
                                "status": r.status,
                                "error": r.error,
                                "quality_score": r.quality_score,
                                "duration_ms": r.duration_ms,
                            }
                            for r in report.results
                        ],
                    },
                )
                db.add(report_row)
                await db.commit()
        except Exception:
            logger.warning("Failed to persist batch report %s", batch_id, exc_info=True)
