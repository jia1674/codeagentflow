from __future__ import annotations

import ast
import logging
import re
import time
from dataclasses import dataclass, field

from app.core.config import get_settings
from app.core.exceptions import (
    HighRiskOperationError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnauthorizedError,
    ValidationError,
)

logger = logging.getLogger(__name__)


# ── Blocked modules / patterns ──

DEFAULT_BLOCKED_MODULES = {"os.system", "subprocess", "socket", "shutil"}
DEFAULT_BLOCKED_PATTERNS = {"../", "/etc/", "/proc/", "\\x00"}
DEFAULT_SQL_BLOCKED_KEYWORDS = {
    "DELETE", "UPDATE", "ALTER", "DROP", "INSERT",
    "CREATE", "TRUNCATE", "GRANT", "REVOKE",
}


@dataclass
class ToolDefinition:
    name: str
    tool_type: str
    description: str = ""
    timeout: int = 60
    memory_limit_mb: int = 512
    cpu_limit: float = 1.0
    network_mode: str = "none"
    read_only: bool = False
    allowed_modules: list[str] = field(default_factory=list)
    blocked_modules: set[str] = field(default_factory=set)
    allowed_paths: list[str] = field(default_factory=list)
    blocked_patterns: set[str] = field(default_factory=set)
    blocked_keywords: set[str] = field(default_factory=set)
    rules: list[str] = field(default_factory=list)


class ToolWhitelist:
    """Manages MCP tool whitelist loaded from tools.yaml."""

    _instance: ToolWhitelist | None = None

    def __init__(self):
        self._tools: dict[str, ToolDefinition] = {}
        self._agent_tools: dict[str, set[str]] = {}

    @classmethod
    def get_instance(cls) -> ToolWhitelist:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls):
        cls._instance = None

    def register(self, tool_def: ToolDefinition):
        self._tools[tool_def.name] = tool_def

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def list_tools(self) -> list[str]:
        return list(self._tools.keys())

    def grant_agent_tool(self, agent_role: str, tool_name: str):
        if tool_name not in self._tools:
            raise ValidationError(f"Unknown tool: {tool_name}")
        self._agent_tools.setdefault(agent_role, set()).add(tool_name)

    def set_agent_tools(self, agent_role: str, tool_names: list[str]):
        for name in tool_names:
            if name not in self._tools:
                raise ValidationError(f"Unknown tool '{name}' for agent '{agent_role}'")
        self._agent_tools[agent_role] = set(tool_names)

    def agent_has_tool(self, agent_role: str, tool_name: str) -> bool:
        allowed = self._agent_tools.get(agent_role, set())
        return tool_name in allowed

    def authorize(self, agent_role: str, tool_name: str):
        if not self.agent_has_tool(agent_role, tool_name):
            raise ToolUnauthorizedError(tool_name)


class RateLimiter:
    """Per-agent per-tool rate limiting using sliding window counts."""

    def __init__(self, max_per_window: int = 10, window_seconds: int = 60):
        self._max = max_per_window
        self._window = window_seconds
        self._buckets: dict[str, list[float]] = {}

    def _key(self, agent_role: str, tool_name: str) -> str:
        return f"{agent_role}::{tool_name}"

    def _prune(self, key: str, now: float):
        cutoff = now - self._window
        if key in self._buckets:
            self._buckets[key] = [t for t in self._buckets[key] if t > cutoff]

    def check(self, agent_role: str, tool_name: str):
        key = self._key(agent_role, tool_name)
        now = time.time()
        self._prune(key, now)
        if len(self._buckets.get(key, [])) >= self._max:
            raise ToolRateLimitError(f"{tool_name} (agent: {agent_role})")
        self._buckets.setdefault(key, []).append(now)

    def reset(self, agent_role: str, tool_name: str):
        key = self._key(agent_role, tool_name)
        self._buckets.pop(key, None)


class SandboxConfig:
    """Sandbox resource configuration — mirrors tools.yaml sandbox.execute settings."""

    def __init__(self):
        s = get_settings()
        self.memory_limit_mb: int = s.harness.sandbox_memory_limit_mb
        self.cpu_limit: float = s.harness.sandbox_cpu_limit
        self.timeout: int = s.harness.tool_timeout
        self.network_mode: str = "none"

    def to_docker_params(self) -> dict:
        return {
            "mem_limit": f"{self.memory_limit_mb}m",
            "cpu_limit": self.cpu_limit,
            "network_mode": self.network_mode,
        }


class ASTSafetyChecker:
    """Scan Python AST for blocked modules and high-risk patterns before sandbox execution."""

    BLOCKED_IMPORTS: set[str] = {"os", "subprocess", "socket", "shutil", "ctypes", "signal", "sys"}
    HIGH_RISK_CALLS: set[str] = {"eval", "exec", "compile", "__import__", "open"}

    def scan(self, code: str) -> tuple[bool, str | None]:
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return False, f"Syntax error in code: {e}"

        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                err = self._check_import(node)
                if err:
                    return False, err
            if isinstance(node, ast.Call):
                err = self._check_call(node)
                if err:
                    return False, err
        return True, None

    def _check_import(self, node: ast.Import | ast.ImportFrom) -> str | None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in self.BLOCKED_IMPORTS:
                    return f"Blocked import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.split(".")[0] in self.BLOCKED_IMPORTS:
                return f"Blocked import from: {node.module}"
        return None

    def _check_call(self, node: ast.Call) -> str | None:
        if isinstance(node.func, ast.Name) and node.func.id in self.HIGH_RISK_CALLS:
            return f"High-risk builtin call blocked: {node.func.id}()"
        return None


class IOLimiter:
    """Validate tool input/output size limits."""

    def __init__(self, max_input_chars: int = 100_000, max_output_chars: int = 500_000):
        self.max_input = max_input_chars
        self.max_output = max_output_chars

    def validate_input(self, payload: dict | str) -> tuple[bool, str | None]:
        text = payload if isinstance(payload, str) else str(payload)
        if len(text) > self.max_input:
            return False, f"Input exceeds {self.max_input} chars (got {len(text)})"
        return True, None

    def validate_output(self, text: str) -> tuple[bool, str | None]:
        if len(text) > self.max_output:
            return False, f"Output exceeds {self.max_output} chars (got {len(text)})"
        return True, None


class SQLGuard:
    """Block non-read-only SQL statements."""

    BLOCKED = re.compile(
        r"\b(DELETE|UPDATE|ALTER|DROP|INSERT|CREATE|TRUNCATE|GRANT|REVOKE)\b",
        re.IGNORECASE,
    )

    def check(self, sql: str) -> tuple[bool, str | None]:
        match = self.BLOCKED.search(sql)
        if match:
            return False, f"Read-only violation: {match.group(1)} statements are blocked"
        return True, None
