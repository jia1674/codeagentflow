"""OpenTelemetry distributed tracing for agent pipeline execution.

Spans created per the 6-category standard:
  - ``turn.start`` / ``turn.end`` — pipeline turn lifecycle
  - ``agent.execute`` — per-agent execution (with status, tokens, duration)
  - ``llm.call`` — per-LLM API call (child of agent.execute)
  - ``tool.call`` — per-MCP tool invocation (child of agent.execute)
  - ``retrieval.snapshot`` — context / RAG retrieval events
  - ``boundary.enforcement`` — guardrail checks (auth, rate-limit, safety)
  - ``recovery.loop`` — correction / retry cycles

All tracing is **best-effort** — if OpenTelemetry is not installed or the
exporter is unreachable, execution continues normally.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import logging
import time
from typing import Any, Callable

logger = logging.getLogger(__name__)

# ── Deferred imports to avoid hard dependency on opentelemetry ──

_otel_available: bool | None = None
_TracerProvider: Any = None
_SpanKind: Any = None
_StatusCode: Any = None
_Resource: Any = None
_OTLPSpanExporter: Any = None
_BatchSpanProcessor: Any = None
_trace_api: Any = None

_CURRENT_TRACER: Any = None
_EXPORTER_STARTED: bool = False

# Context variable holding the current agent span — used so LLM/tool calls
# inside an agent execution can attach as children.
_current_agent_span: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "_current_agent_span", default=None
)


def _ensure_imports() -> bool:
    """Lazy-import OpenTelemetry; returns True if available."""
    global _otel_available, _TracerProvider, _SpanKind, _StatusCode
    global _Resource, _OTLPSpanExporter, _BatchSpanProcessor, _trace_api
    if _otel_available is not None:
        return _otel_available
    try:
        from opentelemetry import trace as _trace_api
        from opentelemetry.sdk.resources import Resource as _Resource
        from opentelemetry.sdk.trace import TracerProvider as _TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor as _BatchSpanProcessor
        from opentelemetry.trace import SpanKind as _SpanKind
        from opentelemetry.trace import StatusCode as _StatusCode

        # OTLP exporter is optional (gRPC-based)
        try:
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
                OTLPSpanExporter as _OTLPSpanExporter,
            )
        except ImportError:
            _OTLPSpanExporter = None

        _otel_available = True
        return True
    except ImportError:
        _otel_available = False
        return False


def get_tracer(name: str = "codeagentflow"):
    """Get (or create) the application tracer.

    On first call, auto-configures with OTLP exporter if a collector endpoint
    is configured.  Returns a no-op tracer if OpenTelemetry is not installed.
    """
    global _CURRENT_TRACER, _EXPORTER_STARTED
    if _CURRENT_TRACER is not None:
        return _CURRENT_TRACER

    if not _ensure_imports():
        # Return a no-op proxy
        class _NoopTracer:
            def start_as_current_span(self, *args, **kwargs):
                return _NoopSpan()

        class _NoopSpan:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def set_attribute(self, *a): pass
            def set_status(self, *a): pass
            def add_event(self, *a): pass
            def end(self, *a): pass

        _CURRENT_TRACER = _NoopTracer()
        return _CURRENT_TRACER

    if not _EXPORTER_STARTED:
        _EXPORTER_STARTED = True
        # Try OTLP endpoint from settings
        try:
            from app.core.config import get_settings
            s = get_settings()
            otlp_endpoint = getattr(s, "otel_endpoint", None) or ""
        except Exception:
            otlp_endpoint = ""

        if otlp_endpoint and _OTLPSpanExporter is not None:
            try:
                exporter = _OTLPSpanExporter(endpoint=otlp_endpoint, insecure=True)
                provider = _TracerProvider(
                    resource=_Resource(attributes={"service.name": "codeagentflow"}),
                )
                provider.add_span_processor(_BatchSpanProcessor(exporter))
                _trace_api.set_tracer_provider(provider)
                logger.info("OpenTelemetry tracing enabled → %s", otlp_endpoint)
            except Exception:
                logger.warning("OTLP exporter setup failed", exc_info=True)

    _CURRENT_TRACER = _trace_api.get_tracer(name)
    return _CURRENT_TRACER


# ── Span helpers ──


@contextlib.contextmanager
def start_agent_span(
    agent_role: str,
    task_id: str,
    attributes: dict[str, Any] | None = None,
):
    """Context manager wrapping agent execution in a trace span.

    Sets ``_current_agent_span`` so nested LLM/tool calls can attach as
    children automatically.
    """
    tracer = get_tracer()
    attrs = {
        "agent.role": agent_role,
        "task.id": task_id or "",
        **(attributes or {}),
    }
    token = None
    with tracer.start_as_current_span(
        f"agent.{agent_role}",
        kind=_SpanKind.INTERNAL if _ensure_imports() else None,
        attributes=attrs,
    ) as span:
        token = _current_agent_span.set(span)
        start = time.monotonic()
        try:
            yield span
        except Exception as exc:
            if _ensure_imports():
                span.set_status(_StatusCode(2), str(exc)[:256])  # ERROR
                span.set_attribute("error", True)
                span.set_attribute("error.message", str(exc)[:500])
            raise
        finally:
            elapsed_ms = (time.monotonic() - start) * 1000
            if _ensure_imports():
                span.set_attribute("duration_ms", int(elapsed_ms))
            if token is not None:
                _current_agent_span.reset(token)
                token = None


@contextlib.contextmanager
def start_llm_span(
    provider: str,
    model: str,
    task_id: str | None = None,
):
    """Context manager for a single LLM API call span.

    Automatically attaches as a child of the current agent span if one is
    active, otherwise creates a root-level span.
    """
    tracer = get_tracer()
    parent = _current_agent_span.get(None)
    attrs = {
        "llm.provider": provider,
        "llm.model": model,
        "task.id": task_id or "",
    }
    ctx: Any = contextlib.nullcontext()
    if parent is not None and _ensure_imports():
        ctx = _trace_api.use_span(parent)
    with ctx:
        with tracer.start_as_current_span(
            f"llm.{provider}",
            kind=_SpanKind.CLIENT if _ensure_imports() else None,
            attributes=attrs,
        ) as span:
            start = time.monotonic()
            try:
                yield span
            except Exception as exc:
                if _ensure_imports():
                    span.set_status(_StatusCode(2), str(exc)[:256])
                    span.set_attribute("error", True)
                raise
            finally:
                elapsed_ms = (time.monotonic() - start) * 1000
                if _ensure_imports():
                    span.set_attribute("duration_ms", int(elapsed_ms))


@contextlib.contextmanager
def start_tool_span(
    tool_name: str,
    agent_role: str,
    task_id: str | None = None,
):
    """Context manager for a single MCP tool invocation span."""
    tracer = get_tracer()
    parent = _current_agent_span.get(None)
    attrs = {
        "tool.name": tool_name,
        "agent.role": agent_role,
        "task.id": task_id or "",
    }
    ctx: Any = contextlib.nullcontext()
    if parent is not None and _ensure_imports():
        ctx = _trace_api.use_span(parent)
    with ctx:
        with tracer.start_as_current_span(
            f"tool.{tool_name}",
            kind=_SpanKind.INTERNAL if _ensure_imports() else None,
            attributes=attrs,
        ) as span:
            start = time.monotonic()
            try:
                yield span
            except Exception:
                if _ensure_imports():
                    span.set_status(_StatusCode(2))
                    span.set_attribute("error", True)
                raise
            finally:
                elapsed_ms = (time.monotonic() - start) * 1000
                if _ensure_imports():
                    span.set_attribute("duration_ms", int(elapsed_ms))


@contextlib.contextmanager
def start_recovery_span(
    fix_count: int,
    task_id: str,
    next_action: str = "",
):
    """Context manager for correction / recovery loop span."""
    tracer = get_tracer()
    attrs = {
        "recovery.fix_count": fix_count,
        "recovery.next_action": next_action,
        "task.id": task_id,
    }
    with tracer.start_as_current_span(
        "recovery.loop",
        kind=_SpanKind.INTERNAL if _ensure_imports() else None,
        attributes=attrs,
    ) as span:
        try:
            yield span
        except Exception:
            if _ensure_imports():
                span.set_status(_StatusCode(2))
            raise


def record_boundary_check(
    check_type: str,
    agent_role: str,
    tool_name: str,
    passed: bool,
    reason: str = "",
    task_id: str = "",
):
    """Record a guardrail boundary enforcement event as a span event.

    This is fire-and-forget — it records an event on the current agent span
    rather than creating a new span.
    """
    if not _ensure_imports():
        return
    span = _current_agent_span.get(None)
    if span is None:
        return
    span.add_event(
        "boundary.enforcement",
        attributes={
            "boundary.type": check_type,
            "boundary.passed": passed,
            "boundary.reason": reason[:256] if reason else "",
            "agent.role": agent_role,
            "tool.name": tool_name,
            "task.id": task_id,
        },
    )


def record_retrieval(
    source: str,
    query: str,
    hit_count: int,
    task_id: str = "",
):
    """Record a retrieval/context snapshot event."""
    if not _ensure_imports():
        return
    span = _current_agent_span.get(None)
    if span is None:
        return
    span.add_event(
        "retrieval.snapshot",
        attributes={
            "retrieval.source": source,
            "retrieval.query_preview": query[:200],
            "retrieval.hit_count": hit_count,
            "task.id": task_id,
        },
    )


# ── Decorator for agent node functions ──


def traced_agent(agent_role: str):
    """Decorator that wraps an async agent node function in a trace span.

    Usage::

        @traced_agent("code_dev_agent")
        async def run_code_dev(state: GlobalState, ctx: NodeContext) -> dict:
            ...
    """

    def decorator(func: Callable):
        @functools.wraps(func)
        async def wrapper(state, ctx, *args, **kwargs):
            task_id = getattr(state, "task_id", "") if state else ""
            with start_agent_span(
                agent_role=agent_role,
                task_id=task_id,
                attributes={
                    "pipeline.stage": getattr(state, "current_stage", "") if state else "",
                    "task.fix_count": getattr(state, "fix_count", 0) if state else 0,
                },
            ) as span:
                result = await func(state, ctx, *args, **kwargs)
                if isinstance(result, dict):
                    err = result.get("error")
                    if err and _ensure_imports():
                        span.set_attribute("error", True)
                        span.set_attribute("error.message", str(err)[:500])
                return result

        return wrapper

    return decorator
