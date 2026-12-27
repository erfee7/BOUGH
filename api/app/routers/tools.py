from fastapi import APIRouter

from app.schemas.chat import ToolResponse
from app.tools.registry import registry

router = APIRouter(prefix="/api/chat", tags=["tools"])


@router.get("/tools", response_model=list[ToolResponse])
async def get_tools():
    """Returns the list of currently enabled and registered tools."""
    return [ToolResponse.model_validate(t) for t in registry.list_tools()]