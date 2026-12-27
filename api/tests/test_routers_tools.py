from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.tools.base import Tool, ToolResult
from app.tools.registry import ToolRegistry


async def _dummy_handler(args: dict) -> ToolResult:
    return ToolResult(content="ok")


@pytest.mark.asyncio
async def test_get_tools_returns_empty_list_when_none_registered():
    empty_registry = ToolRegistry()

    with patch("app.routers.tools.registry", empty_registry):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/chat/tools")

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_get_tools_returns_registered_tools():
    reg = ToolRegistry()
    reg.register(
        Tool(
            name="web_search",
            description="Search the web.",
            parameters={"type": "object", "properties": {}},
            handler=_dummy_handler,
        )
    )
    reg.register(
        Tool(
            name="web_fetch",
            description="Fetch a web page.",
            parameters={"type": "object", "properties": {}},
            handler=_dummy_handler,
        )
    )

    with patch("app.routers.tools.registry", reg):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/chat/tools")

    assert response.status_code == 200
    assert response.json() == [
        {"name": "web_search", "description": "Search the web."},
        {"name": "web_fetch", "description": "Fetch a web page."},
    ]