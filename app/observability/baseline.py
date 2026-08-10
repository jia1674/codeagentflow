"""Agent performance baseline & anomaly detection (P3-27).

Tracks per-node execution timings, computes P50/P95 baselines, and detects
executions that deviate >3σ from the mean (potential regressions or failures).
"""

from __future__ import annotations

import logging
import math
import statistics
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

# Minimum samples before anomaly detection activates
_MIN_SAMPLES_FOR_BASELINE: int = 5

# Sigma multiplier for anomaly threshold (>3σ = anomaly)
_ANOMALY_SIGMA: float = 3.0

# Absolute minimum duration (ms) below which we never flag — avoids
# false positives on sub-millisecond noise.
_MIN_ANOMALY_DURATION_MS: float = 200.0


class PerformanceBaseline:
    """Collects per-node timing samples and detects anomalous executions.

    Thread-safe singleton.  Only holds in-memory data — for production use
    the baseline should be persisted alongside Episode data.
    """

    _instance: PerformanceBaseline | None = None

    def __init__(self):
        self._lock = threading.Lock()
        # node_name → list of duration_ms values
        self._samples: dict[str, list[float]] = {}
        # node_name → {p50, p95, mean, std, count}
        self._baselines: dict[str, dict[str, float]] = {}

    @classmethod
    def get_instance(cls) -> PerformanceBaseline:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls):
        cls._instance = None

    def record(self, node_name: str, duration_ms: float) -> None:
        """Record a timing sample for a pipeline node."""
        with self._lock:
            samples = self._samples.setdefault(node_name, [])
            samples.append(duration_ms)
            # Cap history at 500 samples per node to bound memory
            if len(samples) > 500:
                samples.pop(0)
            # Recompute baseline after every sample
            self._recompute_baseline(node_name, samples)

    def _recompute_baseline(
        self, node_name: str, samples: list[float],
    ) -> None:
        """Update cached baseline stats for a node."""
        if len(samples) < _MIN_SAMPLES_FOR_BASELINE:
            return
        sorted_samples = sorted(samples)
        n = len(sorted_samples)
        mean = statistics.mean(sorted_samples)
        self._baselines[node_name] = {
            "p50": sorted_samples[int(n * 0.50)],
            "p95": sorted_samples[int(n * 0.95)] if n >= 20 else sorted_samples[-1],
            "p99": sorted_samples[int(n * 0.99)] if n >= 100 else sorted_samples[-1],
            "mean": round(mean, 1),
            "std": round(statistics.stdev(sorted_samples), 1) if n >= 2 else 0.0,
            "count": n,
            "min": sorted_samples[0],
            "max": sorted_samples[-1],
            "updated_at": time.time(),
        }

    def get_baseline(self, node_name: str) -> dict[str, float] | None:
        """Return cached baseline for a node, or None if insufficient data."""
        with self._lock:
            return self._baselines.get(node_name)

    def check_anomaly(
        self, node_name: str, duration_ms: float,
    ) -> tuple[bool, str]:
        """Check if a timing sample is anomalous compared to baseline.

        Returns ``(is_anomaly, reason)``.  ``is_anomaly=True`` means the
        duration is >3σ above the mean, indicating a possible performance
        regression or hung execution.
        """
        baseline = self.get_baseline(node_name)
        if baseline is None:
            return False, ""

        mean = baseline["mean"]
        std = baseline["std"]

        if std == 0.0:
            # All samples identical — flag only if 2× the mean
            if duration_ms > mean * 2 and duration_ms > _MIN_ANOMALY_DURATION_MS:
                return True, (
                    f"{node_name}: {duration_ms:.0f}ms vs baseline mean {mean:.0f}ms "
                    f"(2× threshold exceeded)"
                )
            return False, ""

        deviation = (duration_ms - mean) / std
        if deviation > _ANOMALY_SIGMA and duration_ms > _MIN_ANOMALY_DURATION_MS:
            return True, (
                f"{node_name}: {duration_ms:.0f}ms is {deviation:.1f}σ above "
                f"baseline (P50={baseline['p50']:.0f}ms, P95={baseline['p95']:.0f}ms, "
                f"mean={mean:.0f}ms, σ={std:.0f}ms)"
            )

        return False, ""

    def summary(self) -> dict:
        """Return a summary of all tracked baselines."""
        with self._lock:
            return {
                node: {
                    "p50_ms": round(b["p50"], 0),
                    "p95_ms": round(b["p95"], 0),
                    "mean_ms": b["mean"],
                    "std_ms": b["std"],
                    "samples": int(b["count"]),
                }
                for node, b in sorted(self._baselines.items())
            }

    def reset(self) -> None:
        """Clear all samples and baselines."""
        with self._lock:
            self._samples.clear()
            self._baselines.clear()
