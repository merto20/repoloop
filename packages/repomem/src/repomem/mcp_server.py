"""stdio MCP server for project memory and spec briefs."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from repomem import __version__
from repomem.toolbox import RepoMemToolbox

logger = logging.getLogger(__name__)


def _create_mcp_instance() -> Any:
    try:
        from mcp.server.mcpserver import MCPServer

        return MCPServer(
            name="repomem",
            instructions=(
                "Call catalog at session start and precheck before editing risky files. "
                "Remember non-obvious gotchas and failed attempts. Use reflect at wrap-up, "
                "audit to prune stale notes, and get_ticket_brief when starting from an issue or spec."
            ),
            version=__version__,
        )
    except ImportError:
        from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

        return FastMCP("repomem")


def create_mcp_server(toolbox: RepoMemToolbox | None = None, repo: Path | None = None) -> Any:
    tools = toolbox or RepoMemToolbox(repo or Path.cwd())
    server = _create_mcp_instance()

    @server.tool(name="remember", description="Append a typed project memory event.")
    def remember(
        kind: str,
        title: str,
        text: str,
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
        tags: list[str] | None = None,
        supersedes: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return tools.remember(
            kind,
            title,
            text,
            paths=paths,
            symbols=symbols,
            tags=tags,
            supersedes=supersedes,
            max_tokens=max_tokens,
        )

    @server.tool(name="recall", description="Search active project memories.")
    def recall(
        query: str,
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
        kinds: list[str] | None = None,
        limit: int = 5,
        max_tokens: int | None = None,
    ) -> str:
        return tools.recall(
            query,
            paths=paths,
            symbols=symbols,
            kinds=kinds,
            limit=limit,
            max_tokens=max_tokens,
        )

    @server.tool(
        name="precheck",
        description="Return active gotchas and failed attempts for paths or symbols.",
    )
    def precheck(
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return tools.precheck(paths=paths, symbols=symbols, max_tokens=max_tokens)

    @server.tool(name="catalog", description="List active memory titles grouped by kind.")
    def catalog(max_tokens: int | None = None) -> str:
        return tools.catalog(max_tokens=max_tokens)

    @server.tool(
        name="audit",
        description="Report stale, duplicate, or repeated memories. apply marks stale events obsolete.",
    )
    def audit(apply: bool = False, max_tokens: int | None = None) -> str:
        return tools.audit(apply=apply, max_tokens=max_tokens)

    @server.tool(name="reflect", description="Write a filtered reflection note if it is durable.")
    def reflect(
        kind: str,
        title: str,
        text: str,
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
        tags: list[str] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return tools.reflect(
            kind,
            title,
            text,
            paths=paths,
            symbols=symbols,
            tags=tags,
            max_tokens=max_tokens,
        )

    @server.tool(
        name="mine",
        description="Propose memories from Cursor or Copilot transcripts. Pass write_ids to persist named candidates.",
    )
    def mine(
        transcripts_dir: str | None = None,
        write_ids: list[str] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return tools.mine(
            transcripts_dir=transcripts_dir,
            write_ids=write_ids,
            max_tokens=max_tokens,
        )

    @server.tool(name="resolve", description="Mark a memory superseded or obsolete.")
    def resolve(
        id: str,
        status: str = "superseded",
        note: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return tools.resolve(id, status=status, note=note, max_tokens=max_tokens)

    @server.tool(name="memory_stats", description="Show memory counts and session telemetry.")
    def memory_stats(max_tokens: int | None = None) -> str:
        return tools.memory_stats(max_tokens=max_tokens)

    @server.tool(
        name="get_ticket_brief",
        description="Build a compact brief from an issue, PR, or local spec.",
    )
    def get_ticket_brief_tool(ref: str, max_tokens: int | None = None) -> str:
        return tools.get_ticket_brief(ref, max_tokens=max_tokens)

    @server.tool(
        name="list_open_specs",
        description="List local specs and open GitHub issues with one-line summaries.",
    )
    def list_open_specs_tool(
        query: str | None = None,
        limit: int = 5,
        max_tokens: int | None = None,
    ) -> str:
        return tools.list_open_specs(query=query, limit=limit, max_tokens=max_tokens)

    return server


def run_stdio_server(repo: Path) -> None:
    logging.basicConfig(level=logging.INFO)
    server = create_mcp_server(repo=repo)
    logger.info("Starting repomem MCP server on stdio for %s", repo)
    server.run(transport="stdio")
