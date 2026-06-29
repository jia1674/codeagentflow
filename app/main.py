from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.context.manager import ContextManager
from app.core.config import get_settings
from app.core.deps import get_db_sessionmaker, reset_orchestrator
from app.core.middleware import (
    ExceptionHandlerMiddleware,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    TraceIDMiddleware,
)
from app.harness.agent_lifecycle import AgentRegistry
from app.harness.interceptor import ExceptionInterceptor
from app.harness.sandbox import (
    ASTSafetyChecker,
    IOLimiter,
    RateLimiter,
    SQLGuard,
    SandboxConfig,
    ToolDefinition,
    ToolWhitelist,
)
from app.llm.manager import LLMManager
from app.mcp.bus import MCPMessageBus
from app.observability.logger import ObservationLogger

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    obs = ObservationLogger.get_instance()
    obs.set_db_factory(get_db_sessionmaker)
    await obs.start()

    llm = LLMManager.get_instance()
    llm.set_observer(obs)

    ctx = ContextManager.get_instance()
    ctx.set_observer(obs)
    ctx.set_llm_manager(llm)
    ctx.set_db_factory(get_db_sessionmaker)
    ctx.global_ctx.load_config(
        standards="Python 3.11+, FastAPI 0.111+, ruff≥0.5",
        constraints="单机Docker部署, 无分布式依赖",
    )

    # Harness — agent registry
    registry = AgentRegistry.get_instance()
    registry.load_from_yaml("config/agents.yaml")

    # Harness — tool whitelist
    import yaml

    tools = ToolWhitelist.get_instance()
    with open("config/tools.yaml", encoding="utf-8") as f:
        tools_config = yaml.safe_load(f)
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
        tools.register(td)

    # Sync agent tool whitelist from agents config
    with open("config/agents.yaml", encoding="utf-8") as f:
        agent_config = yaml.safe_load(f)
    for name, data in agent_config.get("agents", {}).items():
        if "tool_whitelist" in data:
            tools.set_agent_tools(data["role"], data["tool_whitelist"])

        # MCP message bus
    mcp_bus = MCPMessageBus.get_instance()
    mcp_bus.set_db_factory(get_db_sessionmaker)

    logger.info("CodeAgentFlow started")

    yield

    await obs.stop()
    await LLMManager.get_instance().close()
    ContextManager.reset_instance()
    LLMManager.reset_instance()
    ObservationLogger.reset_instance()
    AgentRegistry.reset_instance()
    ToolWhitelist.reset_instance()
    MCPMessageBus.reset_instance()
    reset_orchestrator()
    logger.info("CodeAgentFlow shut down")


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title="CodeAgentFlow",
        description="研发自动化多Agent协同系统",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:8501", "http://127.0.0.1:8501"],
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["X-API-Key", "X-Trace-ID", "Content-Type"],
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(TraceIDMiddleware)
    app.add_middleware(ExceptionHandlerMiddleware)

    app.include_router(api_router)

    @app.get("/health")
    async def health_check():
        return {"status": "ok", "version": "0.1.0"}

    return app


app = create_app()
