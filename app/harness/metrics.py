"""Sandbox execution metrics — structured result types for sandbox runners.

Used by :mod:`app.runners.sandbox` to capture execution telemetry and by
:mod:`app.observability.logger` for structured logging.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SandboxMetrics:
    """Resource and timing metrics captured during sandbox execution."""

    duration_ms: float = 0.0
    peak_memory_mb: float = 0.0
    exit_code: int = 0
    stdout_len: int = 0
    stderr_len: int = 0
    blocked_count: int = 0
    # Phase 6: coverage fields (populated when pytest-cov is available)
    coverage_line_rate: float | None = None
    coverage_branch_rate: float | None = None

    def to_dict(self) -> dict:
        return {
            "duration_ms": self.duration_ms,
            "peak_memory_mb": self.peak_memory_mb,
            "exit_code": self.exit_code,
            "stdout_len": self.stdout_len,
            "stderr_len": self.stderr_len,
            "blocked_count": self.blocked_count,
            "coverage_line_rate": self.coverage_line_rate,
            "coverage_branch_rate": self.coverage_branch_rate,
        }


@dataclass
class SandboxResult:
    """Encapsulates sandbox execution result with structured metrics.

    Replaces bare dict returns from sandbox runners when detailed telemetry
    is needed (e.g., batch execution, observability pipeline).
    """

    passed: int = 0
    failed: int = 0
    errors: int = 0
    total: int = 0
    all_passed: bool = False
    exit_code: int = 0
    summary: str = ""
    failures: list[dict] = field(default_factory=list)
    metrics: SandboxMetrics = field(default_factory=SandboxMetrics)
    skipped: bool = False
    blocked: bool = False
    reason: str = ""
    error: str = ""
    mock: bool = False

    @property
    def pass_rate(self) -> float:
        if self.total <= 0:
            return 0.0
        return self.passed / self.total

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "failed": self.failed,
            "errors": self.errors,
            "total": self.total,
            "all_passed": self.all_passed,
            "exit_code": self.exit_code,
            "summary": self.summary,
            "failures": self.failures,
            "metrics": self.metrics.to_dict(),
            "skipped": self.skipped,
            "blocked": self.blocked,
            "reason": self.reason,
            "error": self.error,
            "mock": self.mock,
        }
