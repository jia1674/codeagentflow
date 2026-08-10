"""Tests for the LLM fallback engine and circuit breaker (ProviderStatus)."""

from __future__ import annotations

import time

from app.llm.fallback import FallbackEngine, ProviderStatus


class TestProviderStatus:
    """Unit tests for the per-provider circuit breaker."""

    def test_circuit_opens_after_three_consecutive_failures(self):
        """Three consecutive failures open the circuit."""
        ps = ProviderStatus(provider="openai")
        assert not ps.is_open

        ps.record_failure()
        assert not ps.is_open  # 1
        ps.record_failure()
        assert not ps.is_open  # 2
        opened = ps.record_failure()
        assert opened is True
        assert ps.is_open  # 3 → open

    def test_success_resets_consecutive_failures(self):
        """A success resets the consecutive failure counter."""
        ps = ProviderStatus(provider="openai")
        ps.record_failure()
        ps.record_failure()
        assert ps.consecutive_failures == 2

        ps.record_success()
        assert ps.consecutive_failures == 0
        assert not ps.is_open

    def test_half_open_after_cooldown(self):
        """After cooldown expires, try_half_open enters half-open (progressive recovery)."""
        ps = ProviderStatus(provider="openai")
        # Force circuit open
        for _ in range(3):
            ps.record_failure()
        assert ps.is_open

        # Manually expire the cooldown
        ps.cooldown_until = 0.0
        can_use = ps.try_half_open()
        assert can_use is True
        # Now in half-open — not fully closed, not fully open
        assert not ps.is_open
        assert ps._half_open  # progressive recovery state
        assert ps._half_open_probe_count == 0

    def test_half_open_full_recovery_requires_two_successes(self):
        """Two consecutive probe successes are required to fully recover from half-open."""
        import time as _time

        ps = ProviderStatus(provider="openai")
        for _ in range(3):
            ps.record_failure()
        ps.cooldown_until = 0.0
        ps.try_half_open()  # enter half-open, allow first probe

        # First success — not enough to fully recover
        ps.record_success()
        assert ps._half_open  # still in half-open
        assert ps._half_open_probe_count == 1

        # Advance past probe interval so second probe is allowed
        ps._last_probe_time = _time.time() - ps.HALF_OPEN_PROBE_INTERVAL - 1
        assert ps.try_half_open()  # allow another probe
        ps.record_success()
        assert not ps._half_open  # fully recovered
        assert not ps.is_open
        assert ps._half_open_probe_count == 0

    def test_half_open_failure_escalates_cooldown(self):
        """A failure during half-open re-opens the circuit with longer cooldown."""
        ps = ProviderStatus(provider="openai")
        for _ in range(3):
            ps.record_failure()
        base_cooldown = ps.cooldown_for("openai")
        ps.cooldown_until = 0.0
        ps.try_half_open()

        # Fail during half-open — should escalate
        triggered = ps.record_failure()
        assert triggered
        assert ps.is_open
        assert not ps._half_open
        # Cooldown should be doubled after escalation
        assert ps.cooldown_until > time.time() + base_cooldown

    def test_half_open_not_ready_during_cooldown(self):
        """try_half_open returns False when cooldown has not elapsed."""
        ps = ProviderStatus(provider="openai")
        for _ in range(3):
            ps.record_failure()
        assert ps.is_open

        # Cooldown is far in the future
        assert ps.cooldown_until > time.time()
        can_use = ps.try_half_open()
        assert can_use is False
        assert ps.is_open  # still open

    def test_half_open_success_then_failure_resets_counter(self):
        """Progressive recovery: failure during half-open re-escalates the circuit.

        After entering half-open, a failure means the downstream is still
        unhealthy — the circuit re-opens with a longer (doubled) cooldown.
        This replaces the old "reset counter to 1" pattern with exponential
        backoff, which prevents ping-pong degradation.
        """
        ps = ProviderStatus(provider="openai")
        # Open the circuit
        for _ in range(3):
            ps.record_failure()
        assert ps.is_open

        # Simulate cooldown expiry → enter half-open
        ps.cooldown_until = 0.0
        ps.try_half_open()
        assert not ps.is_open
        assert ps._half_open  # progressive recovery state

        # A failure during half-open → re-escalates (circuit re-opens)
        reopened = ps.record_failure()
        assert reopened is True  # circuit re-opens with longer cooldown
        assert ps.is_open
        assert not ps._half_open


class TestFallbackEngine:
    """Integration tests for the multi-provider fallback engine."""

    def test_fallback_chain_skips_open_circuits(self):
        engine = FallbackEngine(
            providers=["openai", "deepseek", "ollama"],
            default="openai",
            fallback="ollama",
        )
        # Open openai circuit
        for _ in range(3):
            engine.record_failure("openai")
        assert engine.providers["openai"].is_open

        chain = engine.get_fallback_chain("openai")
        # openai is open, fallback to ollama only
        assert "openai" not in chain
        assert "ollama" in chain

    def test_can_call_uses_half_open(self):
        """can_call() invokes try_half_open for open circuits when cooldown has passed."""
        engine = FallbackEngine(
            providers=["openai", "ollama"],
            default="openai",
            fallback="ollama",
        )
        # Open the circuit
        for _ in range(3):
            engine.record_failure("openai")
        assert engine.providers["openai"].is_open

        # Expire the cooldown
        engine.providers["openai"].cooldown_until = 0.0

        assert engine.can_call("openai") is True
        assert not engine.providers["openai"].is_open  # half_open transitioned
