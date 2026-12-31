"""stdio MCP server for the local prompt cache."""

from __future__ import annotations

import logging
from typing import Any

from localcache import __version__
from localcache.toolbox import LocalCacheToolbox

logger = logging.getLogger(__name__)


def _create_mcp_instance() -> Any:
    try:
        from mcp.server.mcpserver import MCPServer

        return MCPServer(
            name="localcache",
            instructions=(
                "Store large tool outputs on disk and keep short handles in the prompt. "
                "Call cache_put after a large result, cache_get only for the slice needed "
                "this turn, and cache_list after compaction. Do not dump the whole cache "
                "into the conversation."
            ),
            version=__version__,
        )
    except ImportError:
        from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

        return FastMCP("localcache")


def create_mcp_server(toolbox: LocalCacheToolbox | None = None) -> Any:
    tools = toolbox or LocalCacheToolbox()
    server = _create_mcp_instance()

    @server.tool(
        name="cache_put",
        description="Store text on disk and return a short handle, token count, and summary.",
    )
    def cache_put(
        text: str,
        source: str,
        path: str | None = None,
        session_id: str | None = None,
        task_id: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return tools.cache_put(
            text,
            source,
            path=path,
            session_id=session_id,
            task_id=task_id,
            max_tokens=max_tokens,
        )

    @server.tool(
        name="cache_get",
        description="Return a token-bounded slice of a cached blob. Use from_line to continue.",
    )
    def cache_get(
        handle: str,
        from_line: int | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return tools.cache_get(handle, from_line=from_line, max_tokens=max_tokens)

    @server.tool(
        name="cache_peek",
        description="Return handle metadata and summary without the cached body.",
    )
    def cache_peek(handle: str, max_tokens: int | None = None) -> str:
        return tools.cache_peek(handle, max_tokens=max_tokens)

    @server.tool(
        name="cache_list",
        description="List handles for a session or task so the agent can restore after compaction.",
    )
    def cache_list(
        session_id: str | None = None,
        task_id: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return tools.cache_list(session_id=session_id, task_id=task_id, max_tokens=max_tokens)

    @server.tool(
        name="cache_invalidate",
        description="Drop path-keyed entries after edits, or drop stale path entries when path is omitted.",
    )
    def cache_invalidate(path: str | None = None, max_tokens: int | None = None) -> str:
        return tools.cache_invalidate(path, max_tokens=max_tokens)

    @server.tool(
        name="cache_stats",
        description="Show hits, misses, and tokens stored versus tokens returned.",
    )
    def cache_stats(max_tokens: int | None = None) -> str:
        return tools.cache_stats(max_tokens=max_tokens)

    return server


def run_stdio_server() -> None:
    logging.basicConfig(level=logging.INFO)
    server = create_mcp_server()
    logger.info("Starting localcache MCP server on stdio")
    server.run(transport="stdio")
