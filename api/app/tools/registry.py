import asyncio
import json
import logging
import time
from typing import Any

from app.tools.base import Tool, ToolResult

logger = logging.getLogger(__name__)


class ToolRegistry:
    """Explicit registry and safe execution boundary for tools."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool '{tool.name}' is already registered.")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def list_tools(self) -> list[dict[str, str]]:
        """Returns minimal public metadata for all registered tools."""
        return [
            {"name": tool.name, "description": tool.description}
            for tool in self._tools.values()
        ]

    def get_openai_schemas(self, names: list[str]) -> list[dict[str, Any]]:
        """Resolves tool names to OpenAI wire schemas. Raises ValueError on unknown names."""
        schemas = []
        for name in names:
            tool = self._tools.get(name)
            if tool is None:
                raise ValueError(f"Unknown tool: '{name}'")
            schemas.append(tool.to_openai_schema())
        return schemas

    async def execute(
        self,
        name: str,
        raw_arguments: str | None,
    ) -> ToolResult:
        """
        Validates, parses arguments, and executes a tool with timeout protection.
        Operational failures return ToolResult(is_error=True) so the LLM can recover;
        asyncio.CancelledError is always propagated.
        """
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                content=f"Error: Unknown tool '{name}'.",
                is_error=True,
            )

        # Parse JSON arguments from the LLM
        if not raw_arguments or not raw_arguments.strip():
            parsed_args: dict[str, Any] = {}
        else:
            try:
                loaded = json.loads(raw_arguments)
            except json.JSONDecodeError as e:
                return ToolResult(
                    content=f"Error: Invalid JSON arguments for tool '{name}': {e}",
                    is_error=True,
                )
            if not isinstance(loaded, dict):
                return ToolResult(
                    content=f"Error: Arguments for tool '{name}' must be a JSON object.",
                    is_error=True,
                )
            parsed_args = loaded

        start_time = time.time()
        try:
            result = await asyncio.wait_for(tool.handler(parsed_args), timeout=tool.timeout)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            execution_time = time.time() - start_time
            logger.warning("Tool '%s' timed out after %.2fs.", name, tool.timeout)
            return ToolResult(
                content=f"Error: Tool '{name}' timed out after {tool.timeout}s.",
                is_error=True,
                metadata={"server_metrics": {"execution_time": execution_time}},
            )
        except Exception as e:
            execution_time = time.time() - start_time
            logger.error("Tool '%s' raised an unexpected exception: %s", name, e)
            return ToolResult(
                content=f"Error: Tool '{name}' failed: {e}",
                is_error=True,
                metadata={"server_metrics": {"execution_time": execution_time}},
            )

        execution_time = time.time() - start_time
        metadata = dict(result.metadata)
        metadata["server_metrics"] = {"execution_time": execution_time}
        return ToolResult(
            content=result.content,
            is_error=result.is_error,
            metadata=metadata,
        )


# Default application-wide registry
registry = ToolRegistry()