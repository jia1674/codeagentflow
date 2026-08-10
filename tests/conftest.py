from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.main import create_app

TEST_DB_URL = "postgresql+asyncpg://codeagent:codeagent@localhost:5432/test_codeagent_db"


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    engine = create_async_engine(TEST_DB_URL, echo=False)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        await engine.dispose()
        pytest.skip("PostgreSQL not available")
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session:
        yield session
        await session.rollback()
    await engine.dispose()


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


# ── Phase 6+ fixtures: mock LLM + orchestrator for integration testing ──


@pytest.fixture(autouse=True)
def _reset_all_singletons():
    """Reset all singleton instances before each test to prevent state leakage."""
    from app.context.manager import ContextManager
    from app.harness.agent_lifecycle import AgentRegistry
    from app.harness.sandbox import ToolWhitelist
    from app.llm.manager import LLMManager
    from app.mcp.bus import MCPMessageBus
    from app.observability.logger import ObservationLogger

    LLMManager.get_instance().clear_mock_provider()
    ContextManager.reset_instance()
    AgentRegistry.reset_instance()
    ToolWhitelist.reset_instance()
    LLMManager.reset_instance()
    MCPMessageBus.reset_instance()
    ObservationLogger.reset_instance()


@pytest.fixture
def mock_llm():
    """Inject a MockLLMProvider into LLMManager singleton, restore after test."""
    from app.llm.manager import LLMManager
    from tests.fakes.mock_llm_provider import MockLLMProvider

    mgr = LLMManager.get_instance()
    mock = MockLLMProvider()
    mgr.set_mock_provider(mock)
    yield mock
    mgr.clear_mock_provider()


@pytest.fixture
def pipeline_orch(mock_llm):
    """Create a fresh AgentOrchestrator with mock LLM wired in."""
    from app.core.deps import reset_orchestrator
    from app.llm.manager import LLMManager
    from app.orchestration.graph import AgentOrchestrator

    reset_orchestrator()
    orch = AgentOrchestrator(llm_manager=LLMManager.get_instance())
    yield orch
    orch.reset()
    reset_orchestrator()


@pytest.fixture(autouse=True)
def _reset_orch_for_api():
    """Reset orchestrator before any test that uses the FastAPI client."""
    from app.core.deps import reset_orchestrator
    reset_orchestrator()
