"""
MCP Tools API Router
Endpoints for listing and inspecting registered MCP tools.
"""

from typing import List, Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.mcp.registry import tool_registry, ToolDefinition
from app.api.v1.auth import get_current_user
from app.models.models import User

router = APIRouter()


class ToolSummary(BaseModel):
    name: str
    description: str
    category: str
    version: str
    requires_confirmation: bool
    parameter_count: int


@router.get("/", response_model=List[ToolSummary])
async def list_tools(
    category: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    """List all registered MCP tools."""
    tools = tool_registry.list_tools(category=category)
    return [
        ToolSummary(
            name=t.name,
            description=t.description,
            category=t.category,
            version=t.version,
            requires_confirmation=t.requires_confirmation,
            parameter_count=len(t.parameters),
        )
        for t in tools
    ]


@router.get("/{tool_name}", response_model=ToolDefinition)
async def get_tool(
    tool_name: str,
    current_user: User = Depends(get_current_user),
):
    """Get full details of a specific tool."""
    from fastapi import HTTPException
    tool = tool_registry.get_tool(tool_name)
    if not tool:
        raise HTTPException(status_code=404, detail=f"Tool '{tool_name}' not found")
    return tool.definition