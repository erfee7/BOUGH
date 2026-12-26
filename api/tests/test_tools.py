import asyncio
import pytest

from app.tools.base import Tool, ToolResult
from app.tools.registry import ToolRegistry

TEST_ECHO_TOOL_DESC = "Echoes back the given text."

def _make_echo_tool(timeout: float = 5.0) -> Tool:
    async def handler(args: dict) -> ToolResult:
        text = args.get("text", "")
        return ToolResult(content=f"echo: {text}", metadata={"length": len(text)})

    return Tool(
        name="echo",
        description=TEST_ECHO_TOOL_DESC,
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        handler=handler,
        timeout=timeout,
    )

def test_tool_to_openai_schema():
    tool = _make_echo_tool()
    assert tool.to_openai_schema() == {
        "type": "function",
        "function": {
            "name": "echo",
            "description": TEST_ECHO_TOOL_DESC,
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    }

def test_registry_register_and_lookup():
    reg = ToolRegistry()
    tool = _make_echo_tool()
    reg.register(tool)

    assert reg.get("echo") is tool
    assert reg.get("missing") is None
    assert reg.list_tools() == [{"name": "echo", "description": TEST_ECHO_TOOL_DESC}]
    assert len(reg.get_openai_schemas(["echo"])) == 1

def test_registry_rejects_duplicate_name():
    reg = ToolRegistry()
    reg.register(_make_echo_tool())
    with pytest.raises(ValueError) as exc_info:
        reg.register(_make_echo_tool())
    assert "already registered" in str(exc_info.value)


def test_registry_get_openai_schemas_unknown_raises():
    reg = ToolRegistry()
    with pytest.raises(ValueError) as exc_info:
        reg.get_openai_schemas(["nonexistent"])
    assert "Unknown tool" in str(exc_info.value)

@pytest.mark.asyncio
async def test_execute_success_attaches_execution_time():
    reg = ToolRegistry()
    reg.register(_make_echo_tool())

    result = await reg.execute("echo", '{"text": "hello"}')

    assert result.is_error is False
    assert result.content == "echo: hello"
    assert result.metadata["length"] == 5
    assert "execution_time" in result.metadata["server_metrics"]
    assert result.metadata["server_metrics"]["execution_time"] >= 0

@pytest.mark.asyncio
async def test_execute_empty_arguments_treated_as_empty_dict():
    reg = ToolRegistry()
    reg.register(_make_echo_tool())

    result = await reg.execute("echo", "")
    assert result.is_error is False
    assert result.content == "echo: "

    result_none = await reg.execute("echo", None)
    assert result_none.is_error is False
    assert result_none.content == "echo: "

@pytest.mark.asyncio
async def test_execute_unknown_tool_returns_error():
    reg = ToolRegistry()
    reg.register(_make_echo_tool())

    unknown = await reg.execute("ghost", "{}")
    assert unknown.is_error is True
    assert "Unknown tool" in unknown.content

@pytest.mark.asyncio
async def test_execute_invalid_json_returns_error():
    reg = ToolRegistry()
    reg.register(_make_echo_tool())

    bad_json = await reg.execute("echo", "{not valid json")
    assert bad_json.is_error is True
    assert "Invalid JSON" in bad_json.content

    non_object = await reg.execute("echo", "[1, 2, 3]")
    assert non_object.is_error is True
    assert "JSON object" in non_object.content

@pytest.mark.asyncio
async def test_execute_timeout_returns_error():
    async def slow_handler(args: dict) -> ToolResult:
        await asyncio.sleep(5)
        return ToolResult(content="never")

    reg = ToolRegistry()
    reg.register(Tool(name="slow", description="Sleeps.", parameters={}, handler=slow_handler, timeout=0.05))

    result = await reg.execute("slow", "{}")
    assert result.is_error is True
    assert "timed out" in result.content
    assert "execution_time" in result.metadata["server_metrics"]

@pytest.mark.asyncio
async def test_execute_unexpected_exception_returns_error():
    async def broken_handler(args: dict) -> ToolResult:
        raise RuntimeError("boom")

    reg = ToolRegistry()
    reg.register(Tool(name="broken", description="Fails.", parameters={}, handler=broken_handler))

    result = await reg.execute("broken", "{}")
    assert result.is_error is True
    assert "boom" in result.content
    assert "execution_time" in result.metadata["server_metrics"]

@pytest.mark.asyncio
async def test_execute_propagates_cancellation():
    started = asyncio.Event()
    handler_cancelled = False

    async def wait_forever(args: dict) -> ToolResult:
        nonlocal handler_cancelled
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            handler_cancelled = True
            raise
        return ToolResult(content="never")

    reg = ToolRegistry()
    reg.register(Tool(name="wait", description="Waits.", parameters={}, handler=wait_forever))

    task = asyncio.create_task(reg.execute("wait", "{}"))
    await asyncio.wait_for(started.wait(), timeout=1.0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert handler_cancelled is True

@pytest.mark.asyncio
async def test_execute_handler_returned_error_preserves_fields():
    async def failing_handler(args: dict) -> ToolResult:
        return ToolResult(content="HTTP 404", is_error=True, metadata={"status_code": 404})

    reg = ToolRegistry()
    reg.register(Tool(name="fetch", description="Fetches.", parameters={}, handler=failing_handler))

    result = await reg.execute("fetch", "{}")
    assert result.is_error is True
    assert result.content == "HTTP 404"
    assert result.metadata["status_code"] == 404
    assert "execution_time" in result.metadata["server_metrics"]