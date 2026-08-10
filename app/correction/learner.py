"""Correction memory / learning loop (P3-25).

Captures high-frequency correction patterns and stores them for injection
into future task prompts, so the system avoids repeating the same mistakes.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any

logger = logging.getLogger(__name__)

# Minimum occurrences before a pattern is considered "high frequency"
_MIN_PATTERN_OCCURRENCES: int = 2

# Maximum number of patterns to inject into a prompt (to avoid bloat)
_MAX_INJECTED_PATTERNS: int = 3


class CorrectionLearner:
    """Tracks correction patterns across pipeline runs and surfaces
    recurring issues as "历史经验" hints for future prompts.

    Thread-safe singleton — all writes go through a lock.
    """

    _instance: CorrectionLearner | None = None

    def __init__(self):
        import threading
        self._lock = threading.Lock()
        # pattern_signature → {count, last_seen, examples, agent_role, fix_type}
        self._patterns: dict[str, dict[str, Any]] = {}

    @classmethod
    def get_instance(cls) -> CorrectionLearner:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls):
        cls._instance = None

    def record_correction(
        self,
        agent_role: str,
        fix_type: str,
        error_pattern: str,
        fix_description: str,
        target_file: str = "",
    ) -> None:
        """Record a correction event and update pattern frequencies.

        Args:
            agent_role: Which agent required correction.
            fix_type: Type of fix (logic, security, style, etc.).
            error_pattern: Key identifying the error pattern (e.g. "missing_null_check").
            fix_description: What was done to fix it.
            target_file: File that was modified (for context).
        """
        signature = f"{agent_role}::{error_pattern}"
        with self._lock:
            entry = self._patterns.get(signature)
            if entry is None:
                entry = {
                    "count": 0,
                    "agent_role": agent_role,
                    "fix_type": fix_type,
                    "error_pattern": error_pattern,
                    "examples": [],
                    "last_seen": "",
                }
                self._patterns[signature] = entry

            entry["count"] += 1
            entry["last_seen"] = fix_description[:300]
            if len(entry["examples"]) < 5:
                entry["examples"].append({
                    "fix": fix_description[:200],
                    "file": target_file[:100],
                })

    def get_high_frequency_patterns(
        self,
        agent_role: str | None = None,
        min_occurrences: int = _MIN_PATTERN_OCCURRENCES,
    ) -> list[dict]:
        """Return correction patterns that have occurred frequently.

        Args:
            agent_role: Filter to a specific agent, or None for all.
            min_occurrences: Minimum count to be considered "frequent".

        Returns:
            List sorted by count descending, most frequent first.
        """
        with self._lock:
            patterns = [
                v for v in self._patterns.values()
                if v["count"] >= min_occurrences
                and (agent_role is None or v["agent_role"] == agent_role)
            ]
            patterns.sort(key=lambda p: p["count"], reverse=True)
            return patterns

    def build_experience_hint(
        self,
        agent_role: str,
        max_patterns: int = _MAX_INJECTED_PATTERNS,
    ) -> str:
        """Build a "历史经验" string to inject into the agent's prompt.

        Returns an empty string if no high-frequency patterns exist for this agent.
        """
        patterns = self.get_high_frequency_patterns(
            agent_role=agent_role,
        )
        if not patterns:
            return ""

        lines = [
            "\n## 历史经验（来自过往修正记录）",
            "以下是你在此类任务中容易犯的错误，请特别注意避免：\n",
        ]
        for i, p in enumerate(patterns[:max_patterns], 1):
            lines.append(
                f"{i}. **{p['error_pattern']}** "
                f"(已出现 {p['count']} 次，最近修正: {p['last_seen'][:150]})"
            )
        return "\n".join(lines)

    def stats(self) -> dict:
        """Return summary statistics for monitoring."""
        with self._lock:
            by_agent: dict[str, int] = defaultdict(int)
            by_type: dict[str, int] = defaultdict(int)
            for p in self._patterns.values():
                by_agent[p["agent_role"]] += p["count"]
                by_type[p["fix_type"]] += p["count"]
            return {
                "total_patterns": len(self._patterns),
                "total_corrections": sum(p["count"] for p in self._patterns.values()),
                "by_agent": dict(by_agent),
                "by_fix_type": dict(by_type),
                "top_patterns": [
                    {"pattern": p["error_pattern"], "agent": p["agent_role"], "count": p["count"]}
                    for p in sorted(
                        self._patterns.values(),
                        key=lambda x: x["count"], reverse=True,
                    )[:10]
                ],
            }

    def reset(self) -> None:
        """Clear all learned patterns (e.g. between test runs)."""
        with self._lock:
            self._patterns.clear()
