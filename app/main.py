from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import get_settings
from app.core.middleware import (
    ExceptionHandlerMiddleware,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    TraceIDMiddleware,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    # ── Build container (replaces manual get_instance() wiring) ──
    from app.core.container import AppContainer

    container = AppContainer()
    await container.init_all(settings)
    app.state.container = container

    logger.info("CodeAgentFlow started")

    yield

    # ── Shutdown ──
    await container.close_all()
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
    app.add_middleware(RateLimitMiddleware, rate_limit_rps=get_settings().harness.rate_limit_rps)
    app.add_middleware(TraceIDMiddleware)
    app.add_middleware(ExceptionHandlerMiddleware)

    app.include_router(api_router)

    @app.get("/health")
    async def health_check():
        return {"status": "ok", "version": "0.1.0"}

    return app


app = create_app()
