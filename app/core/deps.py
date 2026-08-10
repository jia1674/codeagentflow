from __future__ import annotations

import logging
import threading
from collections.abc import AsyncGenerator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.protocols import (
    AgentRegistryProtocol,
    ContextManagerProtocol,
    LLMManagerProtocol,
    MCPMessageBusProtocol,
    ObservationLoggerProtocol,
    ToolWhitelistProtocol,
)
from app.context.manager import ContextManager
from app.harness.agent_lifecycle import AgentRegistry
from app.harness.sandbox import ToolWhitelist
from app.llm.manager import LLMManager
from app.mcp.bus import MCPMessageBus
from app.observability.logger import ObservationLogger

logger = logging.getLogger(__name__)

# ── DB connection constants ──
_DB_CONNECT_TIMEOUT = 3       # seconds — connection establishment
_DB_COMMAND_TIMEOUT = 5       # seconds — query execution


_engine = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None
_db_lock = threading.Lock()


def get_db_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _engine, _sessionmaker
    if _engine is None:
        with _db_lock:
            if _engine is None:
                settings = get_settings()
                _engine = create_async_engine(
                    settings.database_url,
                    pool_size=10,
                    max_overflow=20,
                    echo=settings.app_env == "development",
                    connect_args={"timeout": _DB_CONNECT_TIMEOUT, "command_timeout": _DB_COMMAND_TIMEOUT}
                    if "postgresql+asyncpg" in settings.database_url else {},
                )
                _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _sessionmaker


async def get_db(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: yields an async DB session from the container's session factory."""
    # Prefer container's session factory; fall back to module-level for test/CLI contexts
    container = getattr(request.app.state, "container", None)
    sessionmaker = (
        container.db_session_factory
        if container is not None and container.db_session_factory is not None
        else get_db_sessionmaker()
    )
    async with sessionmaker() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# ── Preferred FastAPI DI functions (read from container via Request) ──


def _get_from_container(request: Request, attr: str):
    """Helper: read a service from the app container, with legacy fallback."""
    container = getattr(request.app.state, "container", None)
    if container is not None:
        return getattr(container, attr, None)
    return None


def get_llm_manager_from_container(request: Request) -> LLMManagerProtocol:
    svc = _get_from_container(request, "llm_manager")
    return svc if svc is not None else LLMManager.get_instance()


def get_observation_logger_from_container(request: Request) -> ObservationLoggerProtocol:
    svc = _get_from_container(request, "observation_logger")
    return svc if svc is not None else ObservationLogger.get_instance()


def get_context_manager_from_container(request: Request) -> ContextManagerProtocol:
    svc = _get_from_container(request, "context_manager")
    return svc if svc is not None else ContextManager.get_instance()


def get_agent_registry_from_container(request: Request) -> AgentRegistryProtocol:
    svc = _get_from_container(request, "agent_registry")
    return svc if svc is not None else AgentRegistry.get_instance()


def get_tool_whitelist_from_container(request: Request) -> ToolWhitelistProtocol:
    svc = _get_from_container(request, "tool_whitelist")
    return svc if svc is not None else ToolWhitelist.get_instance()


def get_mcp_bus_from_container(request: Request) -> MCPMessageBusProtocol:
    svc = _get_from_container(request, "mcp_bus")
    return svc if svc is not None else MCPMessageBus.get_instance()


# ── Legacy DI functions (backward compat — use the _from_container variants for new code) ──


def get_llm_manager() -> LLMManagerProtocol:
    return LLMManager.get_instance()


def get_observation_logger() -> ObservationLoggerProtocol:
    return ObservationLogger.get_instance()


def get_context_manager() -> ContextManagerProtocol:
    return ContextManager.get_instance()


def get_agent_registry() -> AgentRegistryProtocol:
    return AgentRegistry.get_instance()


def get_tool_whitelist() -> ToolWhitelistProtocol:
    return ToolWhitelist.get_instance()


def get_mcp_bus() -> MCPMessageBusProtocol:
    return MCPMessageBus.get_instance()


def _make_orchestrator():
    """Factory: create a new AgentOrchestrator with all dependencies wired.

    Shared by :func:`get_orchestrator` (singleton) and :func:`create_orchestrator`
    (fresh instance per batch executor).
    """
    from app.harness.interceptor import ExceptionInterceptor
    from app.harness.sandbox import RateLimiter
    from app.orchestration.graph import AgentOrchestrator
    return AgentOrchestrator(
        llm_manager=get_llm_manager(),
        observer=get_observation_logger(),
        context_manager=get_context_manager(),
        db_session_factory=get_db_sessionmaker(),
        tool_whitelist=get_tool_whitelist(),
        rate_limiter=RateLimiter(),
        interceptor=ExceptionInterceptor(observer=get_observation_logger(), agent_registry=get_agent_registry()),
        agent_registry=get_agent_registry(),
    )


_orchestrator = None
_orchestrator_lock = threading.Lock()


def get_orchestrator():
    """Return the singleton AgentOrchestrator, creating it on first access."""
    global _orchestrator
    if _orchestrator is None:
        with _orchestrator_lock:
            if _orchestrator is None:
                _orchestrator = _make_orchestrator()
    return _orchestrator


def reset_orchestrator():
    """Close the current orchestrator (clean up resources) then reset the singleton."""
    global _orchestrator
    with _orchestrator_lock:
        if _orchestrator is not None:
            old = _orchestrator
            _orchestrator = None
            # Schedule async close if an event loop is running
            try:
                import asyncio
                loop = asyncio.get_running_loop()

                async def _safe_close(orch):
                    try:
                        await orch.close()
                    except Exception:
                        logger.warning(
                            "reset_orchestrator: async close failed", exc_info=True
                        )

                loop.create_task(_safe_close(old))
            except RuntimeError:
                # No running loop — best-effort sync cleanup
                if old._checkpointer is not None:
                    try:
                        if hasattr(old._checkpointer, "close"):
                            old._checkpointer.close()
                    except Exception:
                        logger.warning(
                            "reset_orchestrator: failed to close checkpointer synchronously",
                            exc_info=True,
                        )
                old._checkpointer = None


def create_orchestrator():
    """Create a **fresh** orchestrator instance — used by BatchExecutor.

    Unlike :func:`get_orchestrator` (singleton for the API flow), this always
    returns a new instance so concurrent batch cases have isolated state.
    """
    return _make_orchestrator()
