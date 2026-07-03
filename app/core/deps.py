from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.context.manager import ContextManager
from app.harness.agent_lifecycle import AgentRegistry
from app.harness.sandbox import ToolWhitelist
from app.llm.manager import LLMManager
from app.mcp.bus import MCPMessageBus
from app.observability.logger import ObservationLogger


_engine = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_db_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _engine, _sessionmaker
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(
            settings.database_url,
            pool_size=10,
            max_overflow=20,
            echo=settings.app_env == "development",
            connect_args={"timeout": 3, "command_timeout": 5} if "postgresql+asyncpg" in settings.database_url else {},
        )
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _sessionmaker


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    sessionmaker = get_db_sessionmaker()
    async with sessionmaker() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_llm_manager() -> LLMManager:
    return LLMManager.get_instance()


def get_observation_logger() -> ObservationLogger:
    return ObservationLogger.get_instance()


def get_context_manager() -> ContextManager:
    return ContextManager.get_instance()


def get_agent_registry() -> AgentRegistry:
    return AgentRegistry.get_instance()


def get_tool_whitelist() -> ToolWhitelist:
    return ToolWhitelist.get_instance()


def get_mcp_bus() -> MCPMessageBus:
    return MCPMessageBus.get_instance()


_orchestrator = None


def get_orchestrator():
    global _orchestrator
    if _orchestrator is None:
        from app.orchestration.graph import AgentOrchestrator
        _orchestrator = AgentOrchestrator(
            llm_manager=get_llm_manager(),
            observer=get_observation_logger(),
            context_manager=get_context_manager(),
            db_session_factory=get_db_sessionmaker(),
        )
    return _orchestrator


def reset_orchestrator():
    global _orchestrator
    _orchestrator = None
