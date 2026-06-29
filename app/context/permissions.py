from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


class ContextPermissions:
    """
    Declarative permission matrix: Agent × Layer → read/write/none.

    Default rules:
      - planning / code_dev / arbitration → read_write on instant & short
      - unit_test / static_scan / code_review / doc_gen → write-only on instant
      - all agents → read on long & global
    """

    DEFAULT_PERMISSIONS: dict[str, dict[str, str]] = {
        "planning_agent": {
            "layer_instant": "read_write",
            "layer_short": "read_write",
            "layer_long": "read",
            "layer_global": "read",
        },
        "code_dev_agent": {
            "layer_instant": "read_write",
            "layer_short": "read_write",
            "layer_long": "read",
            "layer_global": "read",
        },
        "unit_test_agent": {
            "layer_instant": "write",
            "layer_short": "read",
            "layer_long": "read",
            "layer_global": "read",
        },
        "static_scan_agent": {
            "layer_instant": "write",
            "layer_short": "read",
            "layer_long": "read",
            "layer_global": "read",
        },
        "code_review_agent": {
            "layer_instant": "write",
            "layer_short": "read",
            "layer_long": "read",
            "layer_global": "read",
        },
        "doc_gen_agent": {
            "layer_instant": "write",
            "layer_short": "read",
            "layer_long": "read",
            "layer_global": "read",
        },
        "arbitration_agent": {
            "layer_instant": "read_write",
            "layer_short": "read_write",
            "layer_long": "read",
            "layer_global": "read",
        },
    }

    def __init__(self, permissions: dict | None = None):
        self._matrix = permissions or self.DEFAULT_PERMISSIONS

    def can_read(self, agent_role: str, layer: str) -> bool:
        perm = self._get_perm(agent_role, layer)
        return perm in ("read", "read_write")

    def can_write(self, agent_role: str, layer: str) -> bool:
        perm = self._get_perm(agent_role, layer)
        return perm in ("write", "read_write")

    def get_perm(self, agent_role: str, layer: str) -> str:
        return self._get_perm(agent_role, layer)

    def _get_perm(self, agent_role: str, layer: str) -> str:
        agent_perms = self._matrix.get(agent_role, {})
        return agent_perms.get(layer, "none")

    def validate(self, agent_role: str, layer: str, operation: str) -> bool:
        """Check if agent can perform operation on layer. Returns True if allowed."""
        if operation == "read":
            allowed = self.can_read(agent_role, layer)
        elif operation == "write":
            allowed = self.can_write(agent_role, layer)
        else:
            allowed = False

        if not allowed:
            logger.warning(
                f"Permission denied: {agent_role} trying to {operation} {layer}"
            )
        return allowed

    def update_agent(self, agent_role: str, permissions: dict[str, str]):
        self._matrix[agent_role] = permissions

    def to_dict(self) -> dict:
        return dict(self._matrix)
