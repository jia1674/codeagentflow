from __future__ import annotations

import os

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_agent_registry, get_db, get_observation_logger, get_tool_whitelist
from app.harness.agent_lifecycle import AgentDefinition
from app.harness.interceptor import ExceptionInterceptor, Severity
from app.harness.sandbox import ToolDefinition

router = APIRouter(prefix="/harness")


class AgentRegisterRequest(BaseModel):
    role: str = Field(...)
    description: str = Field(default="")
    model_provider: str | None = None
    temperature: float = 0.2
    max_tokens: int = 4096
    context_permissions: dict[str, str] = Field(default_factory=dict)
    tool_whitelist: list[str] = Field(default_factory=list)


class ToolRegisterRequest(BaseModel):
    name: str = Field(...)
    tool_type: str = Field(...)
    description: str = ""
    timeout: int = 60
    memory_limit_mb: int = 512


class PermissionUpdateRequest(BaseModel):
    agent_role: str = Field(...)
    tool_whitelist: list[str] = Field(default_factory=list)


class ErrorInfoResponse(BaseModel):
    code: int
    msg: str
    data: dict | None = None


@router.post("/agent/register")
async def register_agent(
    config: AgentRegisterRequest,
    db: AsyncSession = Depends(get_db),
    registry=Depends(get_agent_registry),
):
    definition = AgentDefinition(
        role=config.role,
        description=config.description,
        model_provider=config.model_provider,
        temperature=config.temperature,
        max_tokens=config.max_tokens,
        context_permissions=config.context_permissions,
        tool_whitelist=config.tool_whitelist,
    )
    try:
        registry.register(definition)
    except Exception as e:
        return {"code": 5003, "msg": str(e), "data": None}
    return {"code": 0, "msg": "success", "data": {"role": definition.role}}


@router.get("/agent/list")
async def list_agents(
    db: AsyncSession = Depends(get_db),
    registry=Depends(get_agent_registry),
):
    agents = registry.list_definitions()
    return {"code": 0, "msg": "success", "data": {"agents": agents}}


@router.get("/agent/status/{agent_role}")
async def agent_status(
    agent_role: str,
    db: AsyncSession = Depends(get_db),
    registry=Depends(get_agent_registry),
):
    status = registry.get_status(agent_role)
    return {"code": 0, "msg": "success", "data": status}


@router.post("/test/case/create")
async def create_test_case(config: dict, db: AsyncSession = Depends(get_db)):
    return {"code": 0, "msg": "not implemented (V2)", "data": None}


@router.post("/test/batch/run")
async def run_batch(case_ids: list[str], db: AsyncSession = Depends(get_db)):
    return {"code": 0, "msg": "not implemented (V2)", "data": None}


@router.get("/test/report/{batch_id}")
async def get_report(batch_id: str, db: AsyncSession = Depends(get_db)):
    return {"code": 0, "msg": "not implemented (V2)", "data": None}


@router.put("/agent/permission")
async def update_permission(
    req: PermissionUpdateRequest,
    db: AsyncSession = Depends(get_db),
    tools=Depends(get_tool_whitelist),
):
    try:
        tools.set_agent_tools(req.agent_role, req.tool_whitelist)
    except Exception as e:
        return {"code": 5003, "msg": str(e), "data": None}
    return {"code": 0, "msg": "success", "data": {"agent_role": req.agent_role, "updated": True}}
