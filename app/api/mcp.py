from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.core.deps import get_mcp_bus, get_tool_whitelist
from app.harness.sandbox import ToolDefinition
from app.mcp.bus import MCPAdapter, MCPEnvelope

router = APIRouter(prefix="/mcp")


class MCPToolRegisterRequest(BaseModel):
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
    req: MCPToolRegisterRequest,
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
    bus=Depends(get_mcp_bus),
):
    adapter = MCPAdapter(bus)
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
    else:
        return {"code": 5003, "msg": f"Unknown msg_type: {req.msg_type}", "data": None}

    return {"code": 0, "msg": "success", "data": {"message_id": msg_id}}


@router.get("/messages")
async def list_messages(
    task_id: str = Query(default=""),
    sender: str = Query(default=""),
    msg_type: str = Query(default=""),
    limit: int = Query(default=50),
    since: float | None = Query(default=None, description="Filter messages after this Unix timestamp"),
    use_db_fallback: bool = Query(default=True, description="Fall back to DB when memory insufficient"),
    bus=Depends(get_mcp_bus),
):
    msgs = await bus.get_messages(
        task_id=task_id,
        sender=sender,
        msg_type=msg_type,
        limit=limit,
        since=since,
        use_db_fallback=use_db_fallback,
    )
    return {"code": 0, "msg": "success", "data": {"messages": msgs}}
