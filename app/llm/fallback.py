from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum


class FallbackEvent(Enum):
    DEGRADE = "degrade"
    HALF_OPEN = "half_open"
    RECOVER = "recover"
    LOCAL_FAILED = "local_failed"


@dataclass
class ProviderStatus:
    provider: str
    consecutive_failures: int = 0
    total_failures: int = 0
    total_successes: int = 0
    last_failure_time: float = 0.0
    is_open: bool = False
    cooldown_until: float = 0.0
    events: list[dict] = field(default_factory=list)

    COOLDOWN_SECONDS = 300

    def record_success(self):
        self.consecutive_failures = 0
        self.total_successes += 1
        if self.is_open:
            self.is_open = False
            self.events.append({"event": FallbackEvent.RECOVER.value, "time": time.time()})

    def record_failure(self) -> bool:
        """Returns True if this failure triggers a circuit break."""
        self.consecutive_failures += 1
        self.total_failures += 1
        self.last_failure_time = time.time()
        if self.consecutive_failures >= 3:
            self.is_open = True
            self.cooldown_until = time.time() + self.COOLDOWN_SECONDS
            self.events.append({"event": FallbackEvent.DEGRADE.value, "time": time.time()})
            return True
        return False

    def try_half_open(self) -> bool:
        """Returns True if the cooldown period has passed."""
        if not self.is_open:
            return True
        if time.time() >= self.cooldown_until:
            self.is_open = False
            self.consecutive_failures = 0
            self.events.append({"event": FallbackEvent.HALF_OPEN.value, "time": time.time()})
            return True
        return False


class FallbackEngine:
    """Manages provider degradation across cloud→local fallback chain."""

    def __init__(self, providers: list[str], default: str, fallback: str):
        self.providers = {p: ProviderStatus(provider=p) for p in providers}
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
