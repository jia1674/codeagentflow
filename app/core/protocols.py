"""Protocol interfaces for core services — structural subtyping to reduce coupling.

Each Protocol defines the public API surface that external consumers depend on.
Concrete service classes satisfy these protocols implicitly (no inheritance needed).
Use these for type annotations in deps.py, API routes, and orchestration nodes.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

# ──────────────────────────────────────────────────────────────────────
# LLMManagerProtocol
# ──────────────────────────────────────────────────────────────────────


@runtime_checkable
class LLMManagerProtocol(Protocol):
    """Public interface of LLMManager — multi-provider LLM orchestration."""

    def reset_fallback(self) -> None: ...
    def set_mock_provider(self, provider: Any) -> None: ...
    def clear_mock_provider(self) -> None: ...
    def set_dynamic_config(
        self, provider: str, api_key: str = "", model_name: str = "", base_url: str = ""
    ) -> None: ...
    def clear_dynamic_config(self, provider: str | None = None) -> None: ...
    def set_observer(self, observer: Any) -> None: ...
    def enable_replay_mode(self) -> None: ...
    def preload_replay(self, records: list[dict]) -> None: ...

    async def chat(
        self,
        messages: list[dict[str, str]],
        provider: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
        agent_role: str | None = None,
    ) -> tuple[str, dict]: ...

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        provider: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> asyncio.Queue[dict]: ...

    def token_budget_check(
        self, messages: list[dict], provider: str, output_reserve: int = 500
    ) -> bool: ...

    async def close(self) -> None: ...


# ──────────────────────────────────────────────────────────────────────
# ObservationLoggerProtocol
# ──────────────────────────────────────────────────────────────────────


@runtime_checkable
class ObservationLoggerProtocol(Protocol):
    """Public interface of ObservationLogger — structured observability logging."""

    def set_db_factory(self, factory: Callable) -> None: ...
    async def start(self) -> None: ...
    async def stop(self) -> None: ...

    def log_task_event(
        self,
        task_id: str,
        event: str,
        agent_role: str = "",
        node_name: str = "",
        detail: dict | None = None,
    ) -> None: ...

    def log_context_compression(
        self,
        task_id: str,
        snapshot_id: str,
        before_tokens: int,
        after_tokens: int,
        method: str,
    ) -> None: ...

    def log_context_snapshot(
        self,
        task_id: str,
        snapshot_id: str,
        action: str,
        total_tokens: int,
    ) -> None: ...

    def log_agent_call(
        self,
        task_id: str,
        agent_role: str,
        status: str,
        duration_ms: int,
        input_tokens: int = 0,
        output_tokens: int = 0,
        provider: str = "",
        model: str = "",
        error: str = "",
    ) -> None: ...

    def log_tool_call(
        self,
        task_id: str,
        agent_role: str,
        tool_name: str,
        status: str,
        duration_ms: int,
        input_size: int = 0,
        output_size: int = 0,
        error: str = "",
    ) -> None: ...

    def log_llm_call(
        self,
        task_id: str,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        duration_ms: int,
        status: str = "success",
        error: str = "",
        agent_role: str = "",
    ) -> None: ...

    def log_model_fallback(
        self,
        task_id: str,
        from_provider: str,
        to_provider: str,
        reason: str,
    ) -> None: ...

    def log_fuse_event(
        self,
        task_id: str,
        agent_role: str,
        reason: str,
        failure_count: int,
    ) -> None: ...

    def log_permission_block(
        self,
        task_id: str,
        agent_role: str,
        tool_name: str,
        reason: str,
    ) -> None: ...

    def log_sandbox_execution(
        self,
        task_id: str,
        tool_name: str,
        passed: int,
        failed: int,
        errors: int,
        duration_ms: int,
        peak_memory_mb: int,
        blocked: bool,
        coverage_line_rate: float | None = None,
    ) -> None: ...


# ──────────────────────────────────────────────────────────────────────
# ContextManagerProtocol
# ──────────────────────────────────────────────────────────────────────


@runtime_checkable
class ContextManagerProtocol(Protocol):
    """Public interface of ContextManager — four-layer context management."""

    def set_observer(self, observer: Any) -> None: ...
    def set_llm_manager(self, llm_manager: Any) -> None: ...
    def set_db_factory(self, factory: Any) -> None: ...

    def read_instant(self, agent_role: str) -> str: ...
    def write_instant(self, agent_role: str, content: str) -> None: ...
    def read_short(self, agent_role: str) -> str: ...
    def write_short(self, agent_role: str, content: str, source: str = "") -> None: ...
    def get_long_chunks(self, agent_role: str) -> list[str]: ...
    def set_long_chunks(self, agent_role: str, chunks: list[dict]) -> None: ...
    def get_global_config(self, agent_role: str) -> str: ...
    def set_global_config(
        self, agent_role: str, standards: str, constraints: str, prompt: str
    ) -> None: ...

    async def compress_if_needed(self) -> bool: ...
    async def save_snapshot(self, task_id: str, db: Any = None) -> str: ...
    async def load_snapshot(self, task_id: str, db: Any = None) -> bool: ...

    def build_prompt(
        self,
        agent_role: str,
        task_instruction: str,
        disabled_layers: set[str] | None = None,
    ) -> str: ...

    def get_total_tokens(self) -> int: ...
    def get_layer_token_counts(self) -> dict[str, int]: ...


# ──────────────────────────────────────────────────────────────────────
# AgentRegistryProtocol
# ──────────────────────────────────────────────────────────────────────


@runtime_checkable
class AgentRegistryProtocol(Protocol):
    """Public interface of AgentRegistry — agent lifecycle management."""

    def load_from_yaml(self, path: str | Path) -> None: ...
    def register(self, definition: Any) -> str: ...
    def unregister(self, role: str) -> None: ...
    def get_definition(self, role: str) -> Any | None: ...
    def list_definitions(self) -> list[dict]: ...
    def instantiate(self, role: str, task_id: str) -> Any: ...
    def get_agent_instance(self, role: str) -> Any | None: ...
    def start_execution(self, role: str, execution_id: str) -> Any: ...
    def complete_execution(self, role: str) -> None: ...
    def fail_execution(self, role: str) -> None: ...
    def destroy(self, role: str) -> None: ...
    def get_status(self, role: str) -> dict: ...


# ──────────────────────────────────────────────────────────────────────
# ToolWhitelistProtocol
# ──────────────────────────────────────────────────────────────────────


@runtime_checkable
class ToolWhitelistProtocol(Protocol):
    """Public interface of ToolWhitelist — MCP tool registry and authorization."""

    def register(self, tool_def: Any) -> None: ...
    def get(self, name: str) -> Any | None: ...
    def list_tools(self) -> list[str]: ...
    def grant_agent_tool(self, agent_role: str, tool_name: str) -> None: ...
    def grant_agent_tool_for_stage(self, agent_role: str, tool_name: str, stage: str) -> None: ...
    def set_agent_tools(self, agent_role: str, tool_names: list[str]) -> None: ...
    def agent_has_tool(self, agent_role: str, tool_name: str, stage: str | None = None) -> bool: ...
    def authorize(self, agent_role: str, tool_name: str, stage: str | None = None) -> None: ...


# ──────────────────────────────────────────────────────────────────────
# MCPMessageBusProtocol
# ──────────────────────────────────────────────────────────────────────


@runtime_checkable
class MCPMessageBusProtocol(Protocol):
    """Public interface of MCPMessageBus — agent-to-agent pub/sub messaging."""

    def set_db_factory(self, factory: Any) -> None: ...
    def subscribe(self, recipient: str, callback: Callable) -> None: ...
    def unsubscribe(self, recipient: str, callback: Callable) -> None: ...

    async def publish(self, envelope: Any) -> str: ...

    async def get_messages(
        self,
        task_id: str = "",
        sender: str = "",
        msg_type: str = "",
        limit: int = 50,
        since: float | None = None,
        use_db_fallback: bool = True,
    ) -> list[dict]: ...
