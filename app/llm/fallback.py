from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import ClassVar


class FallbackEvent(Enum):
    DEGRADE = "degrade"
    HALF_OPEN = "half_open"
    RECOVER = "recover"
    LOCAL_FAILED = "local_failed"


@dataclass
class ProviderStatus:
    provider: str
    threshold: int = 3
    consecutive_failures: int = 0
    total_failures: int = 0
    total_successes: int = 0
    last_failure_time: float = 0.0
    is_open: bool = False
    cooldown_until: float = 0.0
    events: list[dict] = field(default_factory=list)

    # ── Half-open state (progressive recovery) ──
    # When cooldown expires, the provider enters *half_open* rather than fully
    # closed.  Only one probe request is allowed every HALF_OPEN_PROBE_INTERVAL
    # seconds, and TWO consecutive successes are required to return to closed.
    # This eliminates the ping-pong effect where a freshly recovered provider
    # fails immediately and cycles open→close→open repeatedly.
    _half_open: bool = False
    _half_open_probe_count: int = 0         # consecutive probe successes
    _half_open_probes_required: int = 2     # successes needed to fully recover
    _last_probe_time: float = 0.0
    HALF_OPEN_PROBE_INTERVAL: ClassVar[int] = 30  # seconds between probes

    # Per-provider cooldown in seconds.  Cloud APIs typically need longer
    # cooldowns than local providers.  Falls back to DEFAULT_COOLDOWN.
    _COOLDOWN_MAP: ClassVar[dict[str, int]] = {
        "openai": 300, "deepseek": 300, "dashscope": 600,
        "zhipu": 600, "moonshot": 300, "ollama": 60,
    }
    DEFAULT_COOLDOWN: ClassVar[int] = 300
    MAX_EVENTS = 1000

    @classmethod
    def cooldown_for(cls, provider: str) -> int:
        return cls._COOLDOWN_MAP.get(provider, cls.DEFAULT_COOLDOWN)

    def _record_event(self, event: str) -> None:
        self.events.append({"event": event, "time": time.time()})
        if len(self.events) > self.MAX_EVENTS:
            self.events = self.events[-self.MAX_EVENTS:]

    def record_success(self):
        self.total_successes += 1
        if self._half_open:
            self._half_open_probe_count += 1
            if self._half_open_probe_count >= self._half_open_probes_required:
                # Fully recovered — exit half-open, reset everything
                self._half_open = False
                self._half_open_probe_count = 0
                self.is_open = False
                self.consecutive_failures = 0
                self.cooldown_until = 0.0
                self._record_event(FallbackEvent.RECOVER.value)
            return
        # Normal path: reset failures on success
        self.consecutive_failures = 0
        if self.is_open:
            self.is_open = False
            self._record_event(FallbackEvent.RECOVER.value)

    def record_failure(self) -> bool:
        """Returns True if this failure triggers a circuit break."""
        self.consecutive_failures += 1
        self.total_failures += 1
        self.last_failure_time = time.time()

        # Failure during half-open: escalate back to open with longer cooldown
        if self._half_open:
            self._half_open = False
            self._half_open_probe_count = 0
            self.is_open = True
            # Exponential backoff: double the cooldown on repeated failures
            base = self.cooldown_for(self.provider)
            multiplier = 2 ** min(self.total_failures // self.threshold, 3)
            self.cooldown_until = time.time() + base * multiplier
            self._record_event(FallbackEvent.DEGRADE.value)
            return True

        if self.consecutive_failures >= self.threshold:
            self.is_open = True
            self.cooldown_until = time.time() + self.cooldown_for(self.provider)
            self._record_event(FallbackEvent.DEGRADE.value)
            return True
        return False

    def try_half_open(self) -> bool:
        """Returns True if the provider is allowed to accept a request.

        Implements progressive recovery:
          - **open** + cooldown expired → transition to **half_open**, allow 1 probe
          - **half_open** → allow probes at HALF_OPEN_PROBE_INTERVAL intervals
          - **closed** → always allowed
        """
        if not self.is_open and not self._half_open:
            return True

        now = time.time()

        # Transition from fully open to half-open when cooldown expires
        if self.is_open and not self._half_open and now >= self.cooldown_until:
            self.is_open = False
            self._half_open = True
            self._half_open_probe_count = 0
            self._last_probe_time = now
            self._record_event(FallbackEvent.HALF_OPEN.value)
            return True  # allow the first probe immediately

        # In half-open: throttle probes to one per HALF_OPEN_PROBE_INTERVAL
        if self._half_open:
            if now - self._last_probe_time >= self.HALF_OPEN_PROBE_INTERVAL:
                self._last_probe_time = now
                return True
            return False

        # Still in cooldown
        return False


class FallbackEngine:
    """Manages provider degradation across cloud→local fallback chain."""

    def __init__(self, providers: list[str], default: str, fallback: str, threshold: int | None = None):
        if threshold is None:
            from app.core.config import get_settings
            threshold = get_settings().harness.fuse_threshold
        self.providers = {p: ProviderStatus(provider=p, threshold=threshold) for p in providers}
        self.default = default
        self.fallback = fallback

    def can_call(self, provider: str) -> bool:
        status = self.providers.get(provider)
        if status is None:
            return False
        if not status.is_open:
            return True
        return status.try_half_open()

    def record_success(self, provider: str):
        if provider in self.providers:
            self.providers[provider].record_success()

    def record_failure(self, provider: str) -> bool:
        """Returns True if fallback should be attempted."""
        if provider not in self.providers:
            return False
        return self.providers[provider].record_failure()

    def get_status(self, provider: str) -> ProviderStatus | None:
        return self.providers.get(provider)

    def get_fallback_chain(self, start: str) -> list[str]:
        """Return ordered list of providers to try."""
        chain = [start]
        if start != self.fallback:
            chain.append(self.fallback)
        return [p for p in chain if self.can_call(p)]
