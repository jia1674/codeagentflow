from __future__ import annotations

import asyncio
import ast
import logging
import re
import threading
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
    """Manages MCP tool whitelist loaded from tools.yaml.

    Supports two-tier authorization:
      - **Agent-level**: ``grant_agent_tool(role, tool)`` — global for the agent
      - **Stage-level**: ``grant_agent_tool_for_stage(role, tool, stage)`` —
        restricts the tool to a specific pipeline stage.  For example,
        ``code_dev_agent`` may be granted ``write_file`` only during the
        ``code_dev`` stage, not during ``code_review`` or ``static_scan``.
    """

    _instance: ToolWhitelist | None = None
    _instance_lock = threading.Lock()

    def __init__(self):
        self._tools: dict[str, ToolDefinition] = {}
        self._agent_tools: dict[str, set[str]] = {}             # agent-level grants
        self._stage_tools: dict[str, dict[str, set[str]]] = {}  # stage-level: stage → role → {tools}

    @classmethod
    def get_instance(cls) -> ToolWhitelist:
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls):
        with cls._instance_lock:
            cls._instance = None

    def register(self, tool_def: ToolDefinition):
        self._tools[tool_def.name] = tool_def

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def list_tools(self) -> list[str]:
        return list(self._tools.keys())

    # ── Agent-level grants (global, any stage) ──

    def grant_agent_tool(self, agent_role: str, tool_name: str):
        if tool_name not in self._tools:
            raise ValidationError(f"Unknown tool: {tool_name}")
        self._agent_tools.setdefault(agent_role, set()).add(tool_name)

    def set_agent_tools(self, agent_role: str, tool_names: list[str]):
        for name in tool_names:
            if name not in self._tools:
                raise ValidationError(f"Unknown tool '{name}' for agent '{agent_role}'")
        self._agent_tools[agent_role] = set(tool_names)

    # ── Stage-level grants (only active during a specific pipeline stage) ──

    def grant_agent_tool_for_stage(self, agent_role: str, tool_name: str, stage: str):
        """Grant a tool to an agent ONLY during a specific pipeline stage.

        Example:
            tw.grant_agent_tool_for_stage("code_dev_agent", "write_file", "code_dev")
            tw.authorize("code_dev_agent", "write_file", stage="code_dev")   # → OK
            tw.authorize("code_dev_agent", "write_file", stage="code_review") # → UNAUTHORIZED
        """
        if tool_name not in self._tools:
            raise ValidationError(f"Unknown tool: {tool_name}")
        self._stage_tools.setdefault(stage, {}).setdefault(agent_role, set()).add(tool_name)

    # ── Authorization checks ──

    def agent_has_tool(self, agent_role: str, tool_name: str, stage: str | None = None) -> bool:
        """Check whether an agent is authorized for a tool.

        When ``stage`` is provided, stage-level grants take precedence: if the
        tool is registered at the stage level, it must be explicitly granted
        for this stage.  If no stage-level entry exists for this (agent, tool)
        pair, the global agent-level grant is checked as a fallback.
        """
        # Stage-aware check: if this tool has stage-level grants for this agent,
        # the stage must match exactly.
        if stage:
            stage_grants = self._stage_tools.get(stage, {})
            agent_stage_tools = stage_grants.get(agent_role, set())
            if tool_name in agent_stage_tools:
                return True
            # Check across all stages: if this (agent, tool) pair has any
            # stage-level registration, it's stage-gated — agent-level grant
            # does NOT apply.
            for s, grants in self._stage_tools.items():
                if tool_name in grants.get(agent_role, set()):
                    return False  # stage-gated, and our stage doesn't match

        # Fall back to agent-level grant
        allowed = self._agent_tools.get(agent_role, set())
        return tool_name in allowed

    def authorize(self, agent_role: str, tool_name: str, stage: str | None = None):
        """Raise ``ToolUnauthorizedError`` if the agent is not authorized.

        Args:
            agent_role: Agent role name (e.g. "code_dev_agent").
            tool_name: Tool to check.
            stage: Optional pipeline stage.  When provided, stage-level
                   grants are enforced (see ``agent_has_tool``).
        """
        if not self.agent_has_tool(agent_role, tool_name, stage=stage):
            detail = tool_name
            if stage:
                detail = f"{tool_name} (stage={stage})"
            raise ToolUnauthorizedError(detail)


# ── Tool parameter validation (input guardrail layer) ──

# Dangerous patterns that should never appear in tool parameters,
# regardless of which agent is calling.
_DANGEROUS_PARAM_PATTERNS: list[re.Pattern] = [
    re.compile(r"(?i)(?:rm|del(?:ete)?)\s+(-rf?\s+)?[/~]"),  # destructive file ops
    re.compile(r"(?i)(?:curl|wget)\s+.*\|\s*(?:ba)?sh"),       # pipe to shell
    re.compile(r"(?i)eval\s*\(.*__import__"),                  # dynamic import eval
    re.compile(r"(?i)exec\s*\(.*(?:compile|__)"),              # exec with compiled code
    re.compile(r"(?i)os\.system\s*\(.*(?:rm|del|curl|wget)"),  # os.system with dangerous cmd
    re.compile(r"(?i)subprocess\.(?:call|run|Popen)\s*\(.*(?:shell\s*=\s*True)"),  # shell=True
]


def validate_tool_params(tool_name: str, params: dict | str) -> tuple[bool, str]:
    """Input guardrail: validate tool parameters before execution.

    Checks for dangerous patterns in tool parameters that could indicate
    a prompt-injection or hallucinated destructive operation.

    Returns ``(is_safe, reason)``.
    """
    params_str = str(params)
    for pat in _DANGEROUS_PARAM_PATTERNS:
        if pat.search(params_str):
            return False, f"参数包含危险模式: {pat.pattern!r}"
    return True, ""


def verify_sandbox_output(
    expected_files: list[str],
    working_dir: str,
) -> dict:
    """Post-execution guardrail: verify that expected outputs actually exist.

    Prevents "success hallucination" where the agent claims files were
    written but the filesystem is unchanged.

    Returns a dict with ``{file_path: exists_bool}``.
    """
    import os as _os
    result: dict[str, bool] = {}
    for f in expected_files:
        full = _os.path.join(working_dir, f) if working_dir else f
        result[f] = _os.path.isfile(full)
    return result


class RateLimiter:
    """Per-agent per-tool rate limiting using sliding window counts."""

    def __init__(self, max_per_window: int | None = None, window_seconds: int | None = None):
        s = get_settings()
        self._max = max_per_window if max_per_window is not None else s.harness.max_tool_calls_per_agent
        self._window = window_seconds if window_seconds is not None else s.harness.rate_limit_window_seconds
        self._buckets: dict[str, list[float]] = {}
        self._lock = asyncio.Lock()

    def _key(self, agent_role: str, tool_name: str) -> str:
        return f"{agent_role}::{tool_name}"

    def _prune(self, key: str, now: float):
        cutoff = now - self._window
        if key in self._buckets:
            self._buckets[key] = [t for t in self._buckets[key] if t > cutoff]

    async def check(self, agent_role: str, tool_name: str):
        key = self._key(agent_role, tool_name)
        now = time.time()
        async with self._lock:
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
    """Scan Python AST for blocked modules and high-risk patterns before sandbox execution.

    … with separate *blocked* (hard‑reject) and *warning* (logged but allowed)
    categories.  Warning‑level checks help surface suspicious patterns without
    breaking legitimate generated code.
    """

    BLOCKED_IMPORTS: set[str] = {"os", "subprocess", "socket", "shutil", "ctypes", "signal", "sys"}
    HIGH_RISK_CALLS: set[str] = {"eval", "exec", "compile", "__import__", "open"}

    # ── Warning‑level: suspicious but not outright blocked ──
    WARN_IMPORTS: set[str] = {"requests", "urllib", "http.client", "aiohttp", "httpx"}
    WARN_CALLS: set[str] = {"os.remove", "os.unlink", "os.rmdir", "shutil.rmtree",
                             "tempfile.mkstemp", "tempfile.mkdtemp"}

    def scan(self, code: str) -> tuple[bool, str | None]:
        """Return ``(ok, error_message)``.  Warning‑level findings are logged
        but do not cause the scan to fail."""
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
                self._warn_call(node)
        return True, None

    def scan_with_warnings(self, code: str) -> tuple[bool, str | None, list[str]]:
        """Like :meth:`scan` but also returns a list of warning messages."""
        warnings: list[str] = []
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return False, f"Syntax error in code: {e}", warnings

        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                err = self._check_import(node)
                if err:
                    return False, err, warnings
                w = self._warn_import(node)
                if w:
                    warnings.append(w)
            if isinstance(node, ast.Call):
                err = self._check_call(node)
                if err:
                    return False, err, warnings
                w = self._warn_call(node)
                if w:
                    warnings.append(w)
        return True, None, warnings

    # ── Block checks ──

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

    # ── Warning checks ──

    def _warn_import(self, node: ast.Import | ast.ImportFrom) -> str | None:
        """Return a warning string if the import is suspicious but not blocked."""
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in self.WARN_IMPORTS:
                    return f"Suspicious import (warn): {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.split(".")[0] in self.WARN_IMPORTS:
                return f"Suspicious import from (warn): {node.module}"
        return None

    def _warn_call(self, node: ast.Call) -> str | None:
        """Return a warning string if the call matches a WARN_CALLS pattern."""
        full_name = None
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            full_name = f"{node.func.value.id}.{node.func.attr}"
        elif isinstance(node.func, ast.Name):
            full_name = node.func.id
        if full_name and full_name in self.WARN_CALLS:
            return f"Suspicious call (warn): {full_name}()"
        return None


class IOLimiter:
    """Validate tool input/output size limits."""

    def __init__(self, max_input_chars: int | None = None, max_output_chars: int | None = None):
        s = get_settings()
        self.max_input = max_input_chars if max_input_chars is not None else s.harness.io_max_input_chars
        self.max_output = max_output_chars if max_output_chars is not None else s.harness.io_max_output_chars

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


# ── Non-Python code safety checks (P3-28) ──

# Each entry: (language, list_of_(pattern, severity, message))
# Severity: "block" = hard-reject, "warn" = logged but allowed
_NON_PYTHON_SAFETY_RULES: dict[str, list[tuple[str, str, str]]] = {
    ".js": [
        (r"\beval\s*\(", "warn", "eval() 调用 — 存在代码注入风险"),
        (r"\bFunction\s*\(", "warn", "new Function() 动态执行 — 存在代码注入风险"),
        (r"(?i)\bdocument\.write\s*\(", "warn", "document.write() 可能导致 XSS"),
        (r"(?i)\binnerHTML\s*=", "warn", "innerHTML 赋值可能导致 XSS"),
        (r"\bchild_process\b", "block", "禁止引用 Node.js child_process 模块"),
        (r"\brequire\s*\(\s*['\"]child_process['\"]\s*\)", "block", "禁止 require child_process"),
        (r"\bprocess\.exit\s*\(", "block", "禁止调用 process.exit()"),
    ],
    ".ts": [
        (r"\beval\s*\(", "warn", "eval() 调用 — 存在代码注入风险"),
        (r"(?i)\binnerHTML\s*=", "warn", "innerHTML 赋值可能导致 XSS"),
        (r"\bchild_process\b", "block", "禁止引用 Node.js child_process 模块"),
        (r"\bprocess\.exit\s*\(", "block", "禁止调用 process.exit()"),
    ],
    ".sh": [
        (r"\brm\s+-rf\s+/", "block", "禁止 rm -rf / 危险删除操作"),
        (r"\bcurl\s+.*\|\s*(?:ba)?sh\b", "block", "禁止 curl | sh 管道执行"),
        (r"\bwget\s+.*\|\s*(?:ba)?sh\b", "block", "禁止 wget | sh 管道执行"),
        (r"\bchmod\s+777\b", "warn", "chmod 777 权限过于宽松"),
        (r"\b>?\s*/dev/[a-z]+\b", "block", "禁止直接写入设备文件"),
    ],
    ".sql": [
        (r"\bDROP\s+(?:TABLE|DATABASE|SCHEMA)\b", "block", "禁止 DROP TABLE/DATABASE/SCHEMA"),
        (r"\bTRUNCATE\s+(?:TABLE\s+)?\w", "warn", "TRUNCATE 将删除所有数据"),
        (r"\bDELETE\s+FROM\s+\w", "warn", "DELETE FROM 可能删除所有行（缺少 WHERE）"),
        (r"\bALTER\s+(?:TABLE|DATABASE)\b", "block", "禁止 ALTER TABLE/DATABASE 操作"),
        (r"\bCREATE\s+(?:TABLE|DATABASE|SCHEMA)\b", "warn", "CREATE TABLE/DATABASE 需人工审核"),
    ],
}


def check_non_python_file(ext: str, content: str) -> tuple[bool, list[str], list[str]]:
    """Scan non-Python generated files for dangerous patterns.

    Args:
        ext: File extension including dot (e.g. ``".js"``, ``".sh"``).
        content: File content as string.

    Returns:
        ``(ok, blocked_reasons, warnings)`` — ``ok=False`` means at least
        one ``block``-severity pattern matched and the file should be rejected.
    """
    rules = _NON_PYTHON_SAFETY_RULES.get(ext, [])
    if not rules:
        return True, [], []  # Unknown file type → pass through

    blocked: list[str] = []
    warnings: list[str] = []

    for pattern, severity, message in rules:
        if re.search(pattern, content):
            if severity == "block":
                blocked.append(message)
            else:
                warnings.append(message)

    ok = len(blocked) == 0
    if blocked:
        logger.warning(
            "Non-Python safety check BLOCKED for %s: %s",
            ext, "; ".join(blocked[:3]),
        )
    if warnings:
        logger.info(
            "Non-Python safety check WARN for %s: %s",
            ext, "; ".join(warnings[:3]),
        )
    return ok, blocked, warnings
