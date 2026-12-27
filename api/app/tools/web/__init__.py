from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
import os
from typing import Any

from app.tools.base import Tool, ToolResult
from app.tools.registry import ToolRegistry
from app.tools.web import deepseek
from app.tools.web.types import FetchResult, SearchResult, WebProviderError

logger = logging.getLogger(__name__)

# Hand-editable limits
DEFAULT_SEARCH_COUNT = 5
MAX_SEARCH_COUNT = 20
MAX_FETCH_CHARS = 50_000
MAX_URL_LENGTH = 8192


@dataclass(frozen=True)
class _SearchProvider:
    check_config: Callable[[], str | None]
    execute: Callable[[str, int], Awaitable[list[SearchResult]]]


@dataclass(frozen=True)
class _FetchProvider:
    check_config: Callable[[], str | None]
    execute: Callable[[str], Awaitable[FetchResult]]


# Add new web providers here — no changes needed elsewhere.
SEARCH_PROVIDERS: dict[str, _SearchProvider] = {
    "deepseek": _SearchProvider(
        check_config=deepseek.check_config,
        execute=deepseek.search,
    ),
}

FETCH_PROVIDERS: dict[str, _FetchProvider] = {
    "deepseek": _FetchProvider(
        check_config=deepseek.check_config,
        execute=deepseek.fetch,
    ),
}


def _format_search_results(results: list[SearchResult]) -> str:
    if not results:
        return "No results found."

    blocks: list[str] = []
    for idx, item in enumerate(results, start=1):
        lines = [f"{idx}. {item.title or '(untitled)'}", f"   URL: {item.url}"]
        meta_parts = []
        if item.site_name:
            meta_parts.append(f"Source: {item.site_name}")
        if item.date:
            meta_parts.append(f"Date: {item.date}")
        if meta_parts:
            lines.append("   " + " | ".join(meta_parts))
        if item.summary:
            lines.append(f"   {item.summary}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _build_web_search_tool(provider_name: str, provider: _SearchProvider) -> Tool:
    async def handler(args: dict[str, Any]) -> ToolResult:
        query = args.get("query")
        if not isinstance(query, str) or not query.strip():
            return ToolResult(
                content="Error: 'query' must be a non-empty string.",
                is_error=True,
            )

        raw_count = args.get("count", DEFAULT_SEARCH_COUNT)
        if isinstance(raw_count, bool) or not isinstance(raw_count, int):
            return ToolResult(
                content="Error: 'count' must be an integer.",
                is_error=True,
            )
        count = max(1, min(raw_count, MAX_SEARCH_COUNT))

        try:
            results = await provider.execute(query.strip(), count)
        except WebProviderError as e:
            return ToolResult(
                content=f"Error: {e}",
                is_error=True,
                metadata={"provider": provider_name},
            )

        return ToolResult(
            content=_format_search_results(results),
            is_error=False,
            metadata={"provider": provider_name, "result_count": len(results)},
        )

    return Tool(
        name="web_search",
        description=(
            "Search the web for current information, news, documentation, or references. "
            "Returns titles, URLs, and summaries. Use web_fetch to read the full content of a result URL."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The search query.",
                },
                "count": {
                    "type": "integer",
                    "description": f"Number of results to return (1-{MAX_SEARCH_COUNT}, default {DEFAULT_SEARCH_COUNT}).",
                    "minimum": 1,
                    "maximum": MAX_SEARCH_COUNT,
                },
            },
            "required": ["query"],
        },
        handler=handler,
        timeout=30.0,
    )


def _build_web_fetch_tool(provider_name: str, provider: _FetchProvider) -> Tool:
    async def handler(args: dict[str, Any]) -> ToolResult:
        url = args.get("url")
        if not isinstance(url, str) or not url.strip():
            return ToolResult(
                content="Error: 'url' must be a non-empty string.",
                is_error=True,
            )
        url = url.strip()
        if not (url.startswith("http://") or url.startswith("https://")):
            return ToolResult(
                content="Error: 'url' must start with http:// or https://.",
                is_error=True,
            )
        if len(url) > MAX_URL_LENGTH:
            return ToolResult(
                content=f"Error: 'url' exceeds maximum length of {MAX_URL_LENGTH} characters.",
                is_error=True,
            )

        try:
            page = await provider.execute(url)
        except WebProviderError as e:
            return ToolResult(
                content=f"Error: {e}",
                is_error=True,
                metadata={"provider": provider_name},
            )

        content = page.content
        original_len = len(content)
        truncated = original_len > MAX_FETCH_CHARS
        if truncated:
            content = (
                content[:MAX_FETCH_CHARS]
                + f"\n\n[Content truncated at {MAX_FETCH_CHARS} characters; original length: {original_len} characters]"
            )

        header_lines = []
        if page.title:
            header_lines.append(f"Title: {page.title}")
        header_lines.append(f"URL: {url}")
        output = "\n".join(header_lines) + "\n\n" + content

        return ToolResult(
            content=output,
            is_error=False,
            metadata={
                "provider": provider_name,
                "char_count": original_len,
                "truncated": truncated,
            },
        )

    return Tool(
        name="web_fetch",
        description="Fetch a single web page by URL and return its readable content as Markdown.",
        parameters={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The http:// or https:// URL of the page to fetch.",
                },
            },
            "required": ["url"],
        },
        handler=handler,
        timeout=30.0,
    )


def register_web_tools(target_registry: ToolRegistry) -> None:
    """Registers web_search and web_fetch based on environment configuration."""
    search_name = os.getenv("WEB_SEARCH_PROVIDER", "").strip().lower()
    if not search_name:
        logger.info("Tool 'web_search' disabled (WEB_SEARCH_PROVIDER not set).")
    elif search_name not in SEARCH_PROVIDERS:
        logger.warning(
            "Tool 'web_search' not registered: unknown WEB_SEARCH_PROVIDER='%s' (valid: %s).",
            search_name,
            ", ".join(sorted(SEARCH_PROVIDERS)),
        )
    else:
        provider = SEARCH_PROVIDERS[search_name]
        reason = provider.check_config()
        if reason:
            logger.warning(
                "Tool 'web_search' not registered for provider '%s': %s.",
                search_name,
                reason,
            )
        else:
            target_registry.register(_build_web_search_tool(search_name, provider))
            logger.info("Tool 'web_search' registered (provider: %s).", search_name)

    fetch_name = os.getenv("WEB_FETCH_PROVIDER", "").strip().lower()
    if not fetch_name:
        logger.info("Tool 'web_fetch' disabled (WEB_FETCH_PROVIDER not set).")
    elif fetch_name not in FETCH_PROVIDERS:
        logger.warning(
            "Tool 'web_fetch' not registered: unknown WEB_FETCH_PROVIDER='%s' (valid: %s).",
            fetch_name,
            ", ".join(sorted(FETCH_PROVIDERS)),
        )
    else:
        provider = FETCH_PROVIDERS[fetch_name]
        reason = provider.check_config()
        if reason:
            logger.warning(
                "Tool 'web_fetch' not registered for provider '%s': %s.",
                fetch_name,
                reason,
            )
        else:
            target_registry.register(_build_web_fetch_tool(fetch_name, provider))
            logger.info("Tool 'web_fetch' registered (provider: %s).", fetch_name)