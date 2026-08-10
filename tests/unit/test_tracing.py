"""Tests for OpenTelemetry tracing module (P2-12)."""

import pytest


class TestTracingModule:
    """Test that the tracing module loads and creates no-op spans without otel."""

    def test_import_without_otel(self):
        """Tracing module should import and return no-op tracer without otel SDK."""
        from app.observability.tracing import get_tracer, _ensure_imports

        # _ensure_imports should report otel unavailable in test env
        available = _ensure_imports()
        # Either way, get_tracer returns a usable tracer
        tracer = get_tracer("test")
        assert tracer is not None

    def test_start_agent_span_noop(self):
        """start_agent_span should work as a no-op context manager."""
        from app.observability.tracing import start_agent_span

        with start_agent_span("test_agent", "task-001") as span:
            span.set_attribute("test.key", "value")
            span.set_attribute("llm.input_tokens", 100)
        # No exception = pass

    def test_start_agent_span_propagates_exception(self):
        """start_agent_span should re-raise exceptions from the body."""
        from app.observability.tracing import start_agent_span

        with pytest.raises(ValueError, match="test error"):
            with start_agent_span("test_agent", "task-001"):
                raise ValueError("test error")

    def test_start_llm_span_noop(self):
        """start_llm_span should work as a no-op context manager."""
        from app.observability.tracing import start_llm_span

        with start_llm_span("openai", "gpt-4o", task_id="t1") as span:
            span.set_attribute("llm.input_tokens", 500)
        # No exception = pass

    def test_start_tool_span_noop(self):
        """start_tool_span should work as a no-op context manager."""
        from app.observability.tracing import start_tool_span

        with start_tool_span("write_file", "code_dev_agent", "task-001") as span:
            span.set_attribute("tool.result", "ok")
        # No exception = pass

    def test_start_recovery_span_noop(self):
        """start_recovery_span should work as a no-op context manager."""
        from app.observability.tracing import start_recovery_span

        with start_recovery_span(fix_count=2, task_id="t1", next_action="fix_once") as span:
            pass
        # No exception = pass

    def test_record_boundary_check_noop(self):
        """record_boundary_check should not raise without otel."""
        from app.observability.tracing import record_boundary_check

        record_boundary_check(
            "auth", "code_dev_agent", "write_file",
            passed=True, reason="ok", task_id="t1",
        )
        # No exception = pass

    def test_record_retrieval_noop(self):
        """record_retrieval should not raise without otel."""
        from app.observability.tracing import record_retrieval

        record_retrieval("rag", "test query", hit_count=3, task_id="t1")
        # No exception = pass

    def test_traced_agent_decorator(self):
        """traced_agent decorator should wrap async functions."""
        import asyncio
        from app.observability.tracing import traced_agent

        @traced_agent("code_dev_agent")
        async def dummy_node(state, ctx):
            return {"result": "ok", "error": None}

        class FakeState:
            task_id = "task-001"
            current_stage = "code_dev"
            fix_count = 0

        result = asyncio.run(dummy_node(FakeState(), None))
        assert result == {"result": "ok", "error": None}

    def test_traced_agent_records_error(self):
        """traced_agent decorator should re-raise and record errors on span."""
        import asyncio
        from app.observability.tracing import traced_agent

        @traced_agent("failing_agent")
        async def failing_node(state, ctx):
            raise RuntimeError("agent failure")

        class FakeState:
            task_id = "task-002"
            current_stage = "code_dev"
            fix_count = 0

        with pytest.raises(RuntimeError, match="agent failure"):
            asyncio.run(failing_node(FakeState(), None))
