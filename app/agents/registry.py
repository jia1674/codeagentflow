"""Unified agent descriptor registry — single source of truth for agent metadata.

Replaces the three separate registries that must be kept in sync:
  1. ``_ROLE_SYSTEM_PROMPTS``  (base.py)      — role → system prompt
  2. ``CONTRACTS``              (contracts.py)  — role → Output schema
  3. ``ROLE_CHECKERS``          (self_check.py) — role → self-check function

Usage::

    from app.agents.registry import AGENT_REGISTRY, AgentDescriptor

    desc = AGENT_REGISTRY["planning_agent"]
    desc.system_prompt   # str
    desc.output_schema   # type[ContractModel] | None
    desc.self_checker    # Callable | None
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class AgentDescriptor:
    """All metadata for one agent role in a single place."""

    role: str
    system_prompt: str
    output_schema: type | None = None
    self_checker: Callable[[dict], list[str]] | None = None
    notes: str = ""

    # Derived convenience
    @property
    def has_contract(self) -> bool:
        return self.output_schema is not None

    @property
    def has_self_check(self) -> bool:
        return self.self_checker is not None


# ── Global registry ──
# Populated lazily via ``_build_registry()`` so the three source registries
# are guaranteed to be imported and ready.  Call ``get_agent_registry()``
# instead of accessing the module-level dict directly.

AGENT_REGISTRY: dict[str, AgentDescriptor] = {}
_registry_built = False


def get_agent_registry() -> dict[str, AgentDescriptor]:
    """Return the unified registry, building it on first call."""
    global _registry_built
    if not _registry_built:
        _build_registry()
        _registry_built = True
    return AGENT_REGISTRY


def _build_registry() -> None:
    """Read the three source registries and merge into AgentDescriptors.

    This runs once at first access.  If any role is missing from one of the
    three registries it is logged but not treated as fatal — clarify_agent,
    for instance, intentionally has no output schema or self-check.
    """
    import logging

    _log = logging.getLogger(__name__)

    # Deferred imports to avoid circular dependency at module level
    from app.agents.base import _ROLE_SYSTEM_PROMPTS
    from app.agents.contracts import CONTRACTS
    from app.agents.self_check import ROLE_CHECKERS

    # arbitration_agent: has its own ArbitrationAgent subclass with extra methods
    # (arbitrate, record_arbitration_result, etc.) so it's intentionally excluded
    # from _ROLE_SYSTEM_PROMPTS / create_agent().  Pull its system prompt directly.
    from app.agents.prompts import ARBITRATION_SYSTEM

    _SPECIAL_CASES: dict[str, dict[str, Any]] = {
        "arbitration_agent": {"system_prompt": ARBITRATION_SYSTEM,
                              "notes": "Custom ArbitrationAgent subclass — not in create_agent() factory"},
        "clarify_agent": {"notes": "Free-form Q&A — intentionally no output schema or self-check"},
    }

    all_roles: set[str] = set()
    all_roles.update(_ROLE_SYSTEM_PROMPTS.keys())
    all_roles.update(CONTRACTS.keys())
    all_roles.update(ROLE_CHECKERS.keys())
    all_roles.update(_SPECIAL_CASES.keys())

    for role in sorted(all_roles):
        special = _SPECIAL_CASES.get(role, {})
        system_prompt = _ROLE_SYSTEM_PROMPTS.get(role) or special.get("system_prompt", "")
        output_schema = CONTRACTS.get(role)
        self_checker = ROLE_CHECKERS.get(role)
        notes = special.get("notes", "")

        missing: list[str] = []
        if not system_prompt:
            missing.append("system_prompt")
        if output_schema is None and role != "clarify_agent":
            missing.append("output_schema")
        if self_checker is None and role != "clarify_agent":
            missing.append("self_checker")

        if missing:
            _log.warning(
                "AgentRegistry: role=%r missing %s",
                role, ", ".join(missing),
            )

        AGENT_REGISTRY[role] = AgentDescriptor(
            role=role,
            system_prompt=system_prompt,
            output_schema=output_schema,
            self_checker=self_checker,
            notes=notes,
        )

    _log.info("AgentRegistry built: %d roles registered", len(AGENT_REGISTRY))


def validate_registry_integrity() -> list[str]:
    """Check that all production roles are complete across all three registries.

    Returns a list of human-readable issues (empty = all good).
    Call this from a startup check or test.
    """
    registry = get_agent_registry()
    issues: list[str] = []

    for role, desc in registry.items():
        if role == "clarify_agent":
            continue
        if not desc.system_prompt:
            issues.append(f"{role}: missing system_prompt")
        if desc.output_schema is None:
            issues.append(f"{role}: missing output_schema (CONTRACTS)")
        if desc.self_checker is None:
            issues.append(f"{role}: missing self_checker (ROLE_CHECKERS)")

    # Cross-check: are there roles in the source registries not in the unified one?
    from app.agents.base import _ROLE_SYSTEM_PROMPTS
    from app.agents.contracts import CONTRACTS
    from app.agents.self_check import ROLE_CHECKERS

    for role in _ROLE_SYSTEM_PROMPTS:
        if role not in registry:
            issues.append(f"{role}: in _ROLE_SYSTEM_PROMPTS but not in registry")
    for role in CONTRACTS:
        if role not in registry:
            issues.append(f"{role}: in CONTRACTS but not in registry")
    for role in ROLE_CHECKERS:
        if role not in registry:
            issues.append(f"{role}: in ROLE_CHECKERS but not in registry")

    return issues
