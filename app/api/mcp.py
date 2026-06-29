from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db, get_mcp_bus
from app.harness.sandbox import ToolDefinition
from app.core.deps import get_tool_whitelist

router = APIRouter(prefix="/mcp")


class ToolRegisterRequest(BaseModel):
    name: str = Field(...)
    tool_type: str = Field(...)
    description: str = ""


class AgentMessageRequest(BaseModel):
    sender: str = Field(...)
    recipient: str = Field(...)
    msg_type: str = Field(default="agent/request")
    payload: dict = Field(default_factory=dict)
    task_id: str = ""


@router.post("/tool/register")
async def register_tool(
    req: ToolRegisterRequest,
    db: AsyncSession = Depends(get_db),
    tools=Depends(get_tool_whitelist),
):
    td = ToolDefinition(
        name=req.name,
        tool_type=req.tool_type,
        description=req.description,
    )
    try:
        tools.register(td)
    except Exception as e:
        return {"code": 5003, "msg": str(e), "data": None}
    return {"code": 0, "msg": "success", "data": {"name": req.name, "registered": True}}


@router.get("/tool/list")
async def list_tools(
    db: AsyncSession = Depends(get_db),
    tools=Depends(get_tool_whitelist),
):
    tool_names = tools.list_tools()
    result = []
    for name in tool_names:
        td = tools.get(name)
        if td:
            result.append({
                "name": td.name,
                "tool_type": td.tool_type,
                "description": td.description,
                "read_only": td.read_only,
            })
    return {"code": 0, "msg": "success", "data": {"tools": result}}


@router.post("/send")
async def send_message(
    req: AgentMessageRequest,
    db: AsyncSession = Depends(get_db),
    bus=Depends(get_mcp_bus),
):
    from app.mcp.bus import MCPEnvelope, MCPAdapter

    adapter = MCPAdapter(bus)
    msg_id = ""
    if req.msg_type == "agent/request":
        msg_id = await adapter.agent_request(
            req.sender, req.recipient, req.payload, req.task_id
        )
    elif req.msg_type == "agent/response":
        msg_id = await adapter.agent_response(
            req.sender, req.recipient, req.payload, req.task_id
        )
    elif req.msg_type == "agent/signal":
        signal = req.payload.get("signal", "")
        data = req.payload.get("data", {})
        msg_id = await adapter.send_signal(
            req.sender, req.recipient, signal, data, req.task_id
        )

    return {"code": 0, "msg": "success", "data": {"message_id": msg_id}}


@router.get("/messages")
async def list_messages(
    task_id: str = Query(default=""),
    sender: str = Query(default=""),
    msg_type: str = Query(default=""),
    limit: int = Query(default=50),
    db: AsyncSession = Depends(get_db),
    bus=Depends(get_mcp_bus),
):
    msgs = await bus.get_messages(task_id, sender, msg_type, limit)
    return {"code": 0, "msg": "success", "data": {"messages": msgs}}
