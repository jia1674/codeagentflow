from __future__ import annotations

import logging
import traceback
from enum import Enum
from typing import Any

from app.core.exceptions import (
    AppException,
    HarnessFuseError,
    HighRiskOperationError,
    SandboxExecutionError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnauthorizedError,
)

logger = logging.getLogger(__name__)


class Severity(Enum):
    """Exception severity — drives whether to retry, fuse, or HITL."""

    LIGHT = "light"       # Recoverable, auto-retry up to 2x
    MEDIUM = "medium"     # Needs attention, log + notify
    HEAVY = "heavy"       # Fuse immediately, block task, trigger HITL


SEVERITY_RULES: dict[type[Exception], Severity] = {
    ToolTimeoutError: Severity.LIGHT,
    ToolRateLimitError: Severity.LIGHT,
    ToolUnauthorizedError: Severity.MEDIUM,
    SandboxExecutionError: Severity.MEDIUM,
    HighRiskOperationError: Severity.HEAVY,
    HarnessFuseError: Severity.HEAVY,
}

DEFAULT_SEVERITY = Severity.MEDIUM


class InterceptedError:
    """Normalized error record emitted by the interceptor."""

    def __init__(
        self,
        exception: Exception,
        severity: Severity,
        agent_role: str = "",
        task_id: str = "",
        tool_name: str = "",
    ):
        self.exception = exception
        self.severity = severity
        self.agent_role = agent_role
        self.task_id = task_id
        self.tool_name = tool_name
        self.traceback = traceback.format_exc()
        self.error_code = getattr(exception, "code", 9999)
        self.http_status = getattr(exception, "http_status", 500)

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_code": self.error_code,
            "severity": self.severity.value,
            "message": str(self.exception),
            "agent_role": self.agent_role,
            "task_id": self.task_id,
            "tool_name": self.tool_name,
            "http_status": self.http_status,
        }


class ExceptionInterceptor:
    """Catch, classify, and route exceptions to the appropriate handling path."""

    def __init__(self, observer=None, agent_registry=None):
        self._observer = observer
        self._registry = agent_registry

    def classify(self, exc: Exception) -> Severity:
        if isinstance(exc, AppException):
            for exc_type, severity in SEVERITY_RULES.items():
                if isinstance(exc, exc_type):
                    return severity
        return DEFAULT_SEVERITY

    def intercept(
        self,
        exc: Exception,
        agent_role: str = "",
        task_id: str = "",
        tool_name: str = "",
    ) -> InterceptedError:
        severity = self.classify(exc)
        record = InterceptedError(exc, severity, agent_role, task_id, tool_name)

        if severity == Severity.LIGHT:
            logger.warning(
                f"[LIGHT] {type(exc).__name__} agent={agent_role} "
                f"task={task_id} tool={tool_name}: {exc}"
            )
        elif severity == Severity.MEDIUM:
            logger.error(
                f"[MEDIUM] {type(exc).__name__} agent={agent_role} "
                f"task={task_id} tool={tool_name}: {exc}"
            )
        else:
            logger.critical(
                f"[HEAVY] {type(exc).__name__} agent={agent_role} "
                f"task={task_id} tool={tool_name}: {exc}"
            )
            if self._registry and agent_role:
                self._registry._fuse(agent_role)

        if self._observer:
            try:
                self._observer.log_fuse_event(
                    task_id=task_id or "",
                    agent_role=agent_role,
                    reason=f"[{severity.value}] {type(exc).__name__}: {exc}",
                )
            except Exception:
                logger.warning("Observer log_fuse_event failed", exc_info=True)

        if severity == Severity.HEAVY and not isinstance(exc, HarnessFuseError):
            raise HarnessFuseError(str(exc)) from exc

        return record
