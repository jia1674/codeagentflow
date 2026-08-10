from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

import yaml

from app.core.config import get_settings
from app.core.exceptions import HarnessFuseError, ValidationError

logger = logging.getLogger(__name__)


class AgentStatus(Enum):
    REGISTERED = "registered"
    VALIDATED = "validated"
    LOADING = "loading"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    FUSED = "fused"
    DESTROYED = "destroyed"


@dataclass
class AgentDefinition:
    """Immutable agent configuration loaded from config YAML."""

    role: str
    display_name: str = ""
    description: str = ""
    model_provider: str | None = None
    temperature: float = 0.2
    max_tokens: int = 4096
    context_permissions: dict[str, str] = field(default_factory=dict)
    tool_whitelist: list[str] = field(default_factory=list)

    def validate(self) -> tuple[bool, str | None]:
        if not self.role:
            return False, "agent role is required"
        if not self.role.endswith("_agent"):
            return False, f"agent role must end with '_agent', got: {self.role}"
        valid_perm = {"read", "write", "read_write", "none"}
        for layer, perm in self.context_permissions.items():
            if not layer.startswith("layer_"):
                return False, f"invalid context layer: {layer}"
            if perm not in valid_perm:
                return False, f"invalid permission '{perm}' for {layer}"
        return True, None


@dataclass
class AgentInstance:
    """Runtime instance wrapping an AgentDefinition with mutable state."""

    definition: AgentDefinition
    status: AgentStatus = AgentStatus.REGISTERED
    execution_id: str = ""
    task_id: str = ""
    consecutive_failures: int = 0
    total_calls: int = 0
    created_at: float = field(default_factory=time.time)
    last_run_at: float = 0.0
    _trust_score: float = 0.7

    @property
    def trust_score(self) -> float:
        return self._trust_score

    def record_success(self):
        self.consecutive_failures = 0
        self.total_calls += 1
        self._trust_score = min(1.0, self._trust_score + 0.02)

    def record_failure(self):
        self.consecutive_failures += 1
        self.total_calls += 1
        self._trust_score = max(0.0, self._trust_score - 0.05)

    @property
    def is_alive(self) -> bool:
        return self.status not in (AgentStatus.FUSED, AgentStatus.DESTROYED)


class AgentRegistry:
    """Central registry for agent definitions — loaded once at startup."""

    _instance: AgentRegistry | None = None
    _instance_lock = threading.Lock()

    def __init__(self):
        self._definitions: dict[str, AgentDefinition] = {}
        self._instances: dict[str, AgentInstance] = {}
        self.settings = get_settings()
        self._fuse_threshold: int = self.settings.harness.fuse_threshold
        self._rate_limit_per_agent: int = self.settings.harness.max_tool_calls_per_agent
        self._call_counts: dict[str, list[float]] = {}
        self._call_lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> AgentRegistry:
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls):
        with cls._instance_lock:
            cls._instance = None

    # ── Registration ──

    def load_from_yaml(self, path: str | Path):
        with open(path, encoding="utf-8") as f:
            config = yaml.safe_load(f)
        agents = config.get("agents", {})
        for name, data in agents.items():
            try:
                definition = AgentDefinition(
                    role=data["role"],
                    display_name=name,
                    description=data.get("description", ""),
                    model_provider=data.get("model_provider"),
                    temperature=data.get("temperature", 0.2),
                    max_tokens=data.get("max_tokens", 4096),
                    context_permissions=data.get("context_permissions", {}),
                    tool_whitelist=data.get("tool_whitelist", []),
                )
                self.register(definition)
            except KeyError as e:
                logger.warning(f"Skipping agent '{name}': missing key {e}")

    def register(self, definition: AgentDefinition) -> str:
        ok, err = definition.validate()
        if not ok:
            raise ValidationError(f"Invalid agent definition for '{definition.role}': {err}")
        self._definitions[definition.role] = definition
        logger.info(f"Agent registered: {definition.role}")
        return definition.role

    def unregister(self, role: str):
        self._definitions.pop(role, None)
        self._instances.pop(role, None)

    def get_definition(self, role: str) -> AgentDefinition | None:
        return self._definitions.get(role)

    def list_definitions(self) -> list[dict]:
        return [
            {
                "role": d.role,
                "display_name": d.display_name,
                "description": d.description,
                "model_provider": d.model_provider,
                "tool_whitelist": d.tool_whitelist,
            }
            for d in self._definitions.values()
        ]

    # ── Lifecycle ──

    def instantiate(self, role: str, task_id: str) -> AgentInstance:
        definition = self._definitions.get(role)
        if definition is None:
            raise ValidationError(f"Unknown agent role: {role}")
        # Sliding-window rate limit (N14+N15)
        now = time.time()
        window = self.settings.harness.rate_limit_window_seconds
        with self._call_lock:
            timestamps = self._call_counts.setdefault(role, [])
            # Prune timestamps outside the current window
            timestamps[:] = [t for t in timestamps if now - t < window]
            if len(timestamps) >= self._rate_limit_per_agent:
                raise HarnessFuseError(
                    f"Rate limit exceeded for {role} "
                    f"({len(timestamps)} calls in {window}s, max {self._rate_limit_per_agent})"
                )
            timestamps.append(now)
        instance = AgentInstance(definition=definition, task_id=task_id)
        instance.status = AgentStatus.VALIDATED
        self._instances[role] = instance
        return instance

    def get_agent_instance(self, role: str) -> AgentInstance | None:
        return self._instances.get(role)

    def start_execution(self, role: str, execution_id: str) -> AgentInstance:
        instance = self._instances.get(role)
        if instance is None:
            raise ValidationError(f"Agent not instantiated: {role}")
        if not instance.is_alive:
            raise HarnessFuseError(f"Agent {role} is fused or destroyed")
        instance.status = AgentStatus.RUNNING
        instance.execution_id = execution_id
        instance.last_run_at = time.time()
        return instance

    def complete_execution(self, role: str):
        instance = self._instances.get(role)
        if instance:
            instance.status = AgentStatus.COMPLETED
            instance.record_success()

    def fail_execution(self, role: str):
        instance = self._instances.get(role)
        if instance:
            instance.status = AgentStatus.FAILED
            instance.record_failure()
            if instance.consecutive_failures >= self._fuse_threshold:
                self._fuse(role)

    def _fuse(self, role: str):
        instance = self._instances.get(role)
        if instance:
            instance.status = AgentStatus.FUSED
            logger.warning(f"Agent {role} fused after {instance.consecutive_failures} consecutive failures")

    def un_fuse(self, role: str):
        instance = self._instances.get(role)
        if instance and instance.status == AgentStatus.FUSED:
            instance.status = AgentStatus.VALIDATED
            instance.consecutive_failures = 0
            logger.info(f"Agent {role} unfused")

    def destroy(self, role: str):
        instance = self._instances.pop(role, None)
        if instance:
            instance.status = AgentStatus.DESTROYED

    def get_status(self, role: str) -> dict:
        instance = self._instances.get(role)
        definition = self._definitions.get(role)
        return {
            "role": role,
            "registered": definition is not None,
            "status": instance.status.value if instance else "unknown",
            "trust_score": instance.trust_score if instance else None,
            "consecutive_failures": instance.consecutive_failures if instance else 0,
            "total_calls": instance.total_calls if instance else 0,
            "call_count_session": len(self._call_counts.get(role, [])),
        }
