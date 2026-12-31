"""Local stdio MCP server (`MCPServer` / `FastMCP`) exposing the repoloop tools."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal

from repoloop import __version__
from repoloop.config import RepoLoopConfig, configure_logging
from repoloop.mcp_server.formatting import OutlineDetail, SearchDetail
from repoloop.mcp_server.tools import RepoLoopToolbox

logger = logging.getLogger(__name__)


def _create_mcp_instance() -> Any:
    """Instantiate MCPServer (mcp 2.x) with fallback to FastMCP (mcp 1.x)."""
    try:
        from mcp.server.mcpserver import MCPServer

        return MCPServer(
            name="repoloop",
            instructions=(
                "Always use repoloop MCP tools instead of built-in grep, glob, or full-file "
                "reads for repository context. Orient with get_repo_map, start tasks with "
                "get_task_context, inspect files with get_file_outline(detail='skeleton'), "
                "read code with get_symbol_source (use context_lines=2..5 for edit-ready "
                "surrounding context), and check callers/tests with get_change_impact before "
                "editing. get_symbol_source, get_file_outline, and get_changed_context already "
                "read dirty files from the working tree."
            ),
            version=__version__,
        )
    except ImportError:
        from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

        return FastMCP("repoloop")


def create_mcp_server(
    repo_root: Path,
    config: RepoLoopConfig,
    *,
    db_uri: str | Path | None = None,
    startup_sync: bool = True,
) -> Any:
    """Create and wire the MCP server with all repoloop tools."""
    configure_logging(config.log_level)
    toolbox = RepoLoopToolbox(
        repo_root=repo_root,
        config=config,
        db_uri=db_uri,
        startup_sync=startup_sync,
    )
    server = _create_mcp_instance()

    @server.tool(
        name="search_code",
        description=(
            "Hybrid semantic + BM25 code search across the indexed repository. "
            "Use minimal for locations and names, signature for declarations and short docs, "
            "full for capped code snippets."
        ),
    )
    def search_code(
        query: str,
        path_prefix: str | None = None,
        language: str | None = None,
        kind: str | None = None,
        limit: int = 8,
        detail: SearchDetail = config.mcp.default_detail,
        max_tokens: int | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
        exclude_seen: bool = False,
        force_refresh: bool = False,
        reset_context: bool = False,
    ) -> str:
        return toolbox.search_code(
            query,
            path_prefix=path_prefix,
            language=language,
            kind=kind,
            limit=limit,
            detail=detail,
            max_tokens=max_tokens,
            task_id=task_id,
            session_id=session_id,
            exclude_seen=exclude_seen,
            force_refresh=force_refresh,
            reset_context=reset_context,
        )

    @server.tool(
        name="find_symbol",
        description=(
            "Look up classes, functions, methods, interfaces, types, or constants by name or qualified name."
        ),
    )
    def find_symbol(
        name: str,
        kind: str | None = None,
        path_prefix: str | None = None,
        limit: int = 20,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        return toolbox.find_symbol(
            name,
            kind=kind,
            path_prefix=path_prefix,
            limit=limit,
            max_tokens=max_tokens,
            task_id=task_id,
        )

    @server.tool(
        name="get_symbol_source",
        description=(
            "Return the full source of one symbol by exact name or qualified name. "
            "Dirty files are read from the working tree. "
            "Disambiguate with rel_path or a line inside the symbol. "
            "Use context_lines (0..20) to include surrounding lines for edits, "
            "and from_line to continue truncated output."
        ),
    )
    def get_symbol_source(
        name: str,
        rel_path: str | None = None,
        line: int | None = None,
        from_line: int | None = None,
        context_lines: int = 0,
        max_tokens: int | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
        exclude_seen: bool = False,
        force_refresh: bool = False,
        reset_context: bool = False,
    ) -> str:
        return toolbox.get_symbol_source(
            name,
            rel_path=rel_path,
            line=line,
            from_line=from_line,
            context_lines=context_lines,
            max_tokens=max_tokens,
            task_id=task_id,
            session_id=session_id,
            exclude_seen=exclude_seen,
            force_refresh=force_refresh,
            reset_context=reset_context,
        )

    @server.tool(
        name="get_task_context",
        description=(
            "Build one compact context bundle for a coding task: primary symbol, related hits, "
            "callers, dependencies, tests, and a source excerpt. Pass locations or traceback_text "
            "to start from failure frames such as path:line."
        ),
    )
    def get_task_context(
        task: str = "",
        path_prefix: str | None = None,
        locations: list[str] | None = None,
        traceback_text: str | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        return toolbox.get_task_context(
            task,
            path_prefix=path_prefix,
            locations=locations,
            traceback_text=traceback_text,
            max_tokens=max_tokens,
            task_id=task_id,
        )

    @server.tool(
        name="get_change_impact",
        description=(
            "Show what a symbol change can affect: definition, callers, dependencies, "
            "and related tests. Ambiguous name matches are marked."
        ),
    )
    def get_change_impact(
        symbol: str,
        rel_path: str | None = None,
        line: int | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        return toolbox.get_change_impact(
            symbol,
            rel_path=rel_path,
            line=line,
            max_tokens=max_tokens,
            task_id=task_id,
        )

    @server.tool(
        name="get_file_outline",
        description="List file symbols in source order. Use skeleton for compact nested declarations and line ranges.",
    )
    def get_file_outline(
        rel_path: str,
        max_tokens: int | None = None,
        detail: OutlineDetail = "full",
        task_id: str | None = None,
    ) -> str:
        return toolbox.get_file_outline(
            rel_path, detail=detail, max_tokens=max_tokens, task_id=task_id
        )

    @server.tool(
        name="get_dependencies",
        description=(
            "Inspect upstream and/or downstream import, call, inheritance, and export edges "
            "for a repo-relative file path or symbol (depth 1 or 2)."
        ),
    )
    def get_dependencies(
        target: str,
        direction: Literal["upstream", "downstream", "both"] = "both",
        depth: int = 1,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        return toolbox.get_dependencies(
            target, direction=direction, depth=depth, max_tokens=max_tokens, task_id=task_id
        )

    @server.tool(
        name="get_changed_context",
        description=(
            "Summarize local changes since a Git revision as changed symbols or diff hunks. "
            "Dirty files are read from the working tree."
        ),
    )
    def get_changed_context(
        since: str = "HEAD",
        detail: Literal["symbols", "hunks"] = "symbols",
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        return toolbox.get_changed_context(
            since, detail=detail, max_tokens=max_tokens, task_id=task_id
        )

    @server.tool(
        name="get_repo_map",
        description=(
            "Return a compact repository map for orientation: directories, files, "
            "module summaries, exported symbols, and imports."
        ),
    )
    def get_repo_map(
        path_prefix: str | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        return toolbox.get_repo_map(path_prefix=path_prefix, max_tokens=max_tokens, task_id=task_id)

    @server.tool(
        name="index_status",
        description=(
            "Report index metadata, commit drift, dirty local files, and optionally refresh "
            "from remote storage (Mode A version pins or Mode B latest.json)."
        ),
    )
    def index_status(
        refresh: bool = False, max_tokens: int | None = None, task_id: str | None = None
    ) -> str:
        return toolbox.index_status(refresh=refresh, max_tokens=max_tokens, task_id=task_id)

    @server.tool(
        name="map_locations",
        description=(
            "Map file:line failure frames or a raw traceback to enclosing symbols. "
            "Read-only; does not run commands."
        ),
    )
    def map_locations(
        locations: list[str] | None = None,
        traceback_text: str | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        return toolbox.map_locations(
            locations,
            traceback_text=traceback_text,
            max_tokens=max_tokens,
            task_id=task_id,
        )

    return server


def run_stdio_server(
    repo_root: Path,
    config: RepoLoopConfig,
    *,
    db_uri: str | Path | None = None,
    startup_sync: bool = True,
) -> None:
    """Start the repoloop MCP server over stdio transport (logs routed strictly to stderr)."""
    server = create_mcp_server(
        repo_root=repo_root,
        config=config,
        db_uri=db_uri,
        startup_sync=startup_sync,
    )
    logger.info("Starting repoloop MCP server on stdio for %s", repo_root)
    server.run(transport="stdio")
