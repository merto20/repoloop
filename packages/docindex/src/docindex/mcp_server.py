"""stdio MCP server for local documentation lookup."""

from __future__ import annotations

import logging
from typing import Any

from docindex import __version__
from docindex.toolbox import DocIndexToolbox

logger = logging.getLogger(__name__)


def _create_mcp_instance() -> Any:
    try:
        from mcp.server.mcpserver import MCPServer

        return MCPServer(
            name="docindex",
            instructions=(
                "Use docindex for third-party APIs. Resolve the lockfile-pinned library, "
                "then call get_api_signature or query_docs. Do not guess method parameters."
            ),
            version=__version__,
        )
    except ImportError:
        from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

        return FastMCP("docindex")


def create_mcp_server(toolbox: DocIndexToolbox | None = None) -> Any:
    tools = toolbox or DocIndexToolbox()
    server = _create_mcp_instance()

    @server.tool(
        name="resolve_library",
        description=(
            "Resolve a dependency name to a lockfile-pinned library_id in the local cache."
        ),
    )
    def resolve_library(
        name: str,
        ecosystem: str | None = None,
        repo_path: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return tools.resolve_library(
            name, ecosystem=ecosystem, repo_path=repo_path, max_tokens=max_tokens
        )

    @server.tool(
        name="query_docs",
        description="Search one indexed library with BM25 and return compact excerpts.",
    )
    def query_docs(
        library_id: str,
        query: str,
        kind: str = "all",
        limit: int = 4,
        max_tokens: int | None = None,
    ) -> str:
        return tools.query_docs(library_id, query, kind=kind, limit=limit, max_tokens=max_tokens)

    @server.tool(
        name="get_api_signature",
        description="Return an exact class, method, or function signature and short docstring.",
    )
    def get_api_signature(
        library_id: str,
        symbol: str,
        max_tokens: int | None = None,
    ) -> str:
        return tools.get_api_signature(library_id, symbol, max_tokens=max_tokens)

    @server.tool(
        name="list_libraries",
        description="List indexed libraries and current session telemetry.",
    )
    def list_libraries(
        repo_path: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return tools.list_libraries(repo_path=repo_path, max_tokens=max_tokens)

    return server


def run_stdio_server() -> None:
    logging.basicConfig(level=logging.INFO)
    server = create_mcp_server()
    logger.info("Starting docindex MCP server on stdio")
    server.run(transport="stdio")
