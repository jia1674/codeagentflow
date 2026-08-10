"""Lightweight service container — replaces singleton pattern with explicit DI.

Holds all application-scoped service instances. Created once in lifespan startup,
stored on ``app.state.container``, destroyed in lifespan shutdown.

Usage::

    # In lifespan:
    container = AppContainer()
    await container.init_all(settings)
    app.state.container = container

    # In deps.py:
    def get_llm_manager(request: Request) -> LLMManagerProtocol:
        return request.app.state.container.llm_manager
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)


def _find_project_root() -> Path:
    """Walk up from this file until we find a known project marker."""
    candidate = Path(__file__).resolve().parent
    for _ in range(6):  # at most 6 levels up (app/core/container.py → root is 3)
        if (candidate / "app").is_dir() and (candidate / "config").is_dir():
            return candidate
        candidate = candidate.parent
    # Fallback: assume the conventional layout
    return Path(__file__).resolve().parents[2]


_BASE_DIR = _find_project_root()
_CONFIG_DIR = _BASE_DIR / "config"


@dataclass
class AppContainer:
    """Explicit service container — one-stop access to all app-level singletons."""

    llm_manager: Any = None
    observation_logger: Any = None
    context_manager: Any = None
    agent_registry: Any = None
    tool_whitelist: Any = None
    mcp_bus: Any = None
    db_session_factory: Any = None

    async def init_all(self, settings: Any) -> None:
        """Create and wire all service instances. Call once at startup.

        Mirrors the startup logic previously spread across main.py lifespan.
        """
        from app.core.deps import get_db_sessionmaker

        # B7: validate DB URL before creating engine — a malformed URL
        # (e.g. unexpanded `${DB_USER}`) raises ValueError at startup.
        try:
            from sqlalchemy.engine.url import make_url
            make_url(settings.database_url)
        except Exception:
            logger.warning("Invalid DATABASE_URL — DB features unavailable")
            self.db_session_factory = None
        else:
            self.db_session_factory = get_db_sessionmaker()

        # ── Observation Logger ──
        from app.observability.logger import ObservationLogger

        self.observation_logger = ObservationLogger()
        self.observation_logger.set_db_factory(get_db_sessionmaker)
        await self.observation_logger.start()

        # ── LLM Manager ──
        from app.llm.manager import LLMManager

        self.llm_manager = LLMManager()
        self.llm_manager.set_observer(self.observation_logger)

        # ── Context Manager ──
        from app.context.manager import ContextManager

        self.context_manager = ContextManager()
        self.context_manager.set_observer(self.observation_logger)
        self.context_manager.set_llm_manager(self.llm_manager)
        self.context_manager.set_db_factory(get_db_sessionmaker)
        self.context_manager.global_ctx.load_config(
            standards="Python 3.11+, FastAPI 0.111+, ruff≥0.5",
            constraints="单机Docker部署, 无分布式依赖",
        )

        # ── Agent Registry ──
        from app.harness.agent_lifecycle import AgentRegistry

        self.agent_registry = AgentRegistry()
        try:
            self.agent_registry.load_from_yaml(str(_CONFIG_DIR / "agents.yaml"))
        except FileNotFoundError:
            logger.warning("agents.yaml not found — agent registry will be empty")
        except Exception:
            logger.warning("Failed to load agents.yaml — agent registry will be empty", exc_info=True)

        # ── Tool Whitelist ──
        from app.harness.sandbox import ToolDefinition, ToolWhitelist

        self.tool_whitelist = ToolWhitelist()
        try:
            with open(str(_CONFIG_DIR / "tools.yaml"), encoding="utf-8") as f:
                tools_config = yaml.safe_load(f) or {}
            for name, data in tools_config.get("tools", {}).items():
                td = ToolDefinition(
                    name=name,
                    tool_type=data.get("type", ""),
                    description=data.get("description", ""),
                    timeout=data.get("timeout", 60),
                    **{k: data[k] for k in ["memory_limit_mb", "cpu_limit"] if k in data},
                )
                if "blocked_modules" in data:
                    td.blocked_modules = set(data["blocked_modules"])
                if "allowed_paths" in data:
                    td.allowed_paths = data["allowed_paths"]
                if "blocked_patterns" in data:
                    td.blocked_patterns = set(data["blocked_patterns"])
                if "blocked_keywords" in data:
                    td.blocked_keywords = set(data["blocked_keywords"])
                if "rules" in data:
                    td.rules = data["rules"]
                td.read_only = data.get("read_only", False)
                self.tool_whitelist.register(td)
        except FileNotFoundError:
            logger.warning("tools.yaml not found — tool whitelist will be empty")
        except Exception:
            logger.warning("Failed to load tools.yaml — tool whitelist will be empty", exc_info=True)

        # Sync agent tool whitelist from agents config
        try:
            with open(str(_CONFIG_DIR / "agents.yaml"), encoding="utf-8") as f:
                agent_config = yaml.safe_load(f) or {}
            for name, data in agent_config.get("agents", {}).items():
                if "tool_whitelist" in data:
                    role = data.get("role", name)
                    if role:
                        self.tool_whitelist.set_agent_tools(role, data["tool_whitelist"])
        except FileNotFoundError:
            logger.warning("agents.yaml not found — skipping agent tool whitelist sync")
        except Exception:
            logger.warning("Failed to sync agent tool whitelist — skipping", exc_info=True)

        # ── MCP Message Bus ──
        from app.mcp.bus import MCPMessageBus

        self.mcp_bus = MCPMessageBus()
        self.mcp_bus.set_db_factory(get_db_sessionmaker)

        # ── Sync legacy singletons (backward compat during migration) ──
        self._sync_legacy_singletons()

        logger.info("AppContainer initialized — all services ready")

    def _set_legacy_singletons(self, llm=None, obs=None, ctx=None, reg=None, tools=None, bus=None) -> None:
        """Set all legacy singleton ``_instance`` slots at once.

        Used by :meth:`_sync_legacy_singletons` (sync to container) and
        :meth:`_clear_legacy_singletons` (clear on shutdown).
        """
        from app.context.manager import ContextManager
        from app.harness.agent_lifecycle import AgentRegistry
        from app.harness.sandbox import ToolWhitelist
        from app.llm.manager import LLMManager
        from app.mcp.bus import MCPMessageBus
        from app.observability.logger import ObservationLogger

        LLMManager._instance = llm
        ObservationLogger._instance = obs
        ContextManager._instance = ctx
        AgentRegistry._instance = reg
        ToolWhitelist._instance = tools
        MCPMessageBus._instance = bus

    def _sync_legacy_singletons(self) -> None:
        """Bridge: sync container instances to legacy singleton slots.

        Allows code that still calls ``SomeManager.get_instance()`` to receive
        the container-managed instance. Remove once all call sites are migrated.
        """
        self._set_legacy_singletons(
            llm=self.llm_manager,
            obs=self.observation_logger,
            ctx=self.context_manager,
            reg=self.agent_registry,
            tools=self.tool_whitelist,
            bus=self.mcp_bus,
        )

    async def close_all(self) -> None:
        """Gracefully shut down all services. Call once at shutdown."""
        from app.api.agent import cancel_all_background_tasks
        from app.api.harness import cancel_background_batches
        from app.core.deps import _engine as db_engine

        await cancel_all_background_tasks()
        await cancel_background_batches()

        if self.observation_logger is not None:
            await self.observation_logger.stop()

        if self.llm_manager is not None:
            await self.llm_manager.close()

        # Dispose DB connection pool
        if db_engine is not None:
            await db_engine.dispose()
            logger.info("AppContainer: DB engine disposed")

        # Close the shared RAG embedding provider's HTTP client
        try:
            from app.rag.indexer import RAGIndexer
            await RAGIndexer.close_shared_embedder()
        except Exception:
            logger.warning("AppContainer: failed to close shared embedder", exc_info=True)

        # Clear legacy singleton slots
        self._clear_legacy_singletons()

        logger.info("AppContainer shut down — all services stopped")

    def _clear_legacy_singletons(self) -> None:
        """Clear legacy singleton instance slots after shutdown."""
        self._set_legacy_singletons()
