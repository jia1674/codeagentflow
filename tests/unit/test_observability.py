from __future__ import annotations

import asyncio

import pytest

from app.observability.logger import ObservationLogger, log_agent_call


@pytest.fixture(autouse=True)
def reset_observer():
    yield
    ObservationLogger.reset_instance()


class TestObservationLogger:
    def test_singleton(self):
        a = ObservationLogger.get_instance()
        b = ObservationLogger.get_instance()
        assert a is b

    def test_enqueue_does_not_raise(self):
        obs = ObservationLogger.get_instance()
        obs._enqueue({
            "task_id": "task_001",
            "snapshot_id": None,
            "batch_id": None,
            "agent_role": "code_dev",
            "tool_name": None,
            "level": "INFO",
            "message": "test",
            "metadata": None,
        })

    def test_log_task_event(self):
        obs = ObservationLogger.get_instance()
        obs.log_task_event("task_001", "created")

    def test_log_context_compression(self):
        obs = ObservationLogger.get_instance()
        obs.log_context_compression("task_001", "snap_001", 5000, 3000, "sliding_window")

    def test_log_context_snapshot(self):
        obs = ObservationLogger.get_instance()
        obs.log_context_snapshot("task_001", "snap_001", "save", 3000)

    def test_log_agent_call(self):
        obs = ObservationLogger.get_instance()
        obs.log_agent_call(
            task_id="task_001",
            agent_role="code_dev",
            status="success",
            input_tokens=1500,
            output_tokens=800,
            duration_ms=1200,
        )

    def test_log_agent_call_failed(self):
        obs = ObservationLogger.get_instance()
        obs.log_agent_call(
            task_id="task_001",
            agent_role="code_dev",
            status="failed",
            duration_ms=500,
            extra={"error": "timeout"},
        )

    def test_log_tool_call(self):
        obs = ObservationLogger.get_instance()
        obs.log_tool_call(
            task_id="task_001",
            agent_role="code_dev",
            tool_name="sandbox.execute",
            status="success",
            duration_ms=200,
        )

    def test_log_tool_call_blocked(self):
        obs = ObservationLogger.get_instance()
        obs.log_tool_call(
            task_id="task_001",
            agent_role="code_dev",
            tool_name="sql.query",
            status="blocked",
            blocked=True,
        )

    def test_log_llm_call(self):
        obs = ObservationLogger.get_instance()
        obs.log_llm_call(
            task_id="task_001",
            agent_role="code_dev",
            provider="openai",
            model="gpt-4o",
            status="success",
            usage={"input_tokens": 100, "output_tokens": 50},
            duration_ms=800,
        )

    def test_log_llm_call_failed(self):
        obs = ObservationLogger.get_instance()
        obs.log_llm_call(
            task_id="task_001",
            agent_role="code_dev",
            provider="openai",
            model="gpt-4o",
            status="failed",
            error="timeout",
            duration_ms=60000,
        )

    def test_log_model_fallback(self):
        obs = ObservationLogger.get_instance()
        obs.log_model_fallback("task_001", "openai", "ollama", "3 consecutive failures")

    def test_log_fuse_event(self):
        obs = ObservationLogger.get_instance()
        obs.log_fuse_event("task_001", "code_dev", "3 consecutive failures")

    def test_log_permission_block(self):
        obs = ObservationLogger.get_instance()
        obs.log_permission_block("task_001", "code_dev", "file.write", "not in whitelist")

    def test_queue_full_does_not_raise(self):
        obs = ObservationLogger(buffer_size=3)
        for i in range(10):
            obs._enqueue({
                "task_id": f"task_{i}",
                "snapshot_id": None,
                "batch_id": None,
                "agent_role": None,
                "tool_name": None,
                "level": "INFO",
                "message": f"msg {i}",
                "metadata": None,
            })

    @pytest.mark.asyncio
    async def test_start_stop(self):
        obs = ObservationLogger.get_instance()
        await obs.start()
        assert obs._consumer_task is not None
        await obs.stop()
        assert obs._consumer_task is None


class TestLogAgentCallDecorator:
    @pytest.mark.asyncio
    async def test_decorator_success(self):
        exec_count = 0

        @log_agent_call("test_agent")
        async def fake_execute(self, task_id="task_001"):
            nonlocal exec_count
            exec_count += 1
            return "result"

        result = await fake_execute(None, task_id="task_001")
        assert result == "result"
        assert exec_count == 1

    @pytest.mark.asyncio
    async def test_decorator_failure(self):
        @log_agent_call("test_agent")
        async def fake_execute(self, task_id="task_001"):
            raise RuntimeError("test error")

        with pytest.raises(RuntimeError, match="test error"):
            await fake_execute(None, task_id="task_001")
