from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.task import router as task_router
from app.api.context import router as context_router
from app.api.harness import router as harness_router
from app.api.mcp import router as mcp_router
from app.api.rag import router as rag_router
from app.api.eval import router as eval_router
from app.api.agent import router as agent_router
from app.core.auth import require_api_key

api_router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])

api_router.include_router(task_router, tags=["Task"])
api_router.include_router(context_router, tags=["Context"])
api_router.include_router(harness_router, tags=["Harness"])
api_router.include_router(mcp_router, tags=["MCP"])
api_router.include_router(rag_router, tags=["RAG"])
api_router.include_router(eval_router, tags=["Eval"])
api_router.include_router(agent_router, tags=["Agent"])
