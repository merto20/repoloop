"""stdio MCP server for attaching to live local sessions."""

from __future__ import annotations

import logging
from typing import Any

from sessionattach import __version__
from sessionattach.toolbox import SessionAttachToolbox

logger = logging.getLogger(__name__)


def _create_mcp_instance() -> Any:
    try:
        from mcp.server.mcpserver import MCPServer

        return MCPServer(
            name="sessionattach",
            instructions=(
                "Attach to the developer's already-running Chrome, tmux, database proxy, "
                "or debug adapter. Call list_targets, then attach_session. Do not launch "
                "a fresh unauthenticated session. Detach without closing the user's process."
            ),
            version=__version__,
        )
    except ImportError:
        from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

        return FastMCP("sessionattach")


def create_mcp_server(toolbox: SessionAttachToolbox | None = None) -> Any:
    tools = toolbox or SessionAttachToolbox()
    server = _create_mcp_instance()

    @server.tool(
        name="list_targets",
        description="List allowlisted live Chrome, tmux, database, or DAP targets.",
    )
    def list_targets(kind: str | None = None, max_tokens: int | None = None) -> str:
        return tools.list_targets(kind, max_tokens=max_tokens)

    @server.tool(
        name="attach_session",
        description="Attach to one listed live target and return a session_handle.",
    )
    def attach_session(kind: str, target: str, max_tokens: int | None = None) -> str:
        return tools.attach_session(kind, target, max_tokens=max_tokens)

    @server.tool(
        name="check_ready",
        description="Confirm the attached session is still authenticated and ready.",
    )
    def check_ready(session_handle: str, max_tokens: int | None = None) -> str:
        return tools.check_ready(session_handle, max_tokens=max_tokens)

    @server.tool(
        name="detach_session",
        description="Release a session_handle without closing the user's process.",
    )
    def detach_session(session_handle: str, max_tokens: int | None = None) -> str:
        return tools.detach_session(session_handle, max_tokens=max_tokens)

    @server.tool(name="chrome_snapshot", description="Return the attached Chrome page text.")
    def chrome_snapshot(session_handle: str, max_tokens: int | None = None) -> str:
        return tools.chrome_snapshot(session_handle, max_tokens=max_tokens)

    @server.tool(name="chrome_click", description="Click a selector in the attached Chrome tab.")
    def chrome_click(session_handle: str, selector: str, max_tokens: int | None = None) -> str:
        return tools.chrome_click(session_handle, selector, max_tokens=max_tokens)

    @server.tool(name="chrome_fill", description="Fill a selector in the attached Chrome tab.")
    def chrome_fill(
        session_handle: str, selector: str, value: str, max_tokens: int | None = None
    ) -> str:
        return tools.chrome_fill(session_handle, selector, value, max_tokens=max_tokens)

    @server.tool(
        name="chrome_console", description="Return console messages captured since attach."
    )
    def chrome_console(session_handle: str, max_tokens: int | None = None) -> str:
        return tools.chrome_console(session_handle, max_tokens=max_tokens)

    @server.tool(
        name="chrome_network",
        description="Return failed Chrome network requests captured since attach.",
    )
    def chrome_network(session_handle: str, max_tokens: int | None = None) -> str:
        return tools.chrome_network(session_handle, max_tokens=max_tokens)

    @server.tool(name="tmux_capture", description="Capture the attached tmux pane.")
    def tmux_capture(session_handle: str, max_tokens: int | None = None) -> str:
        return tools.tmux_capture(session_handle, max_tokens=max_tokens)

    @server.tool(name="tmux_send", description="Send keys to the attached tmux pane.")
    def tmux_send(
        session_handle: str,
        keys: str,
        enter: bool = True,
        max_tokens: int | None = None,
    ) -> str:
        return tools.tmux_send(session_handle, keys, enter=enter, max_tokens=max_tokens)

    @server.tool(name="db_schemas", description="List tables on the attached read-only database.")
    def db_schemas(session_handle: str, max_tokens: int | None = None) -> str:
        return tools.db_schemas(session_handle, max_tokens=max_tokens)

    @server.tool(
        name="db_query", description="Run one read-only SQL statement on the attached database."
    )
    def db_query(session_handle: str, sql: str, max_tokens: int | None = None) -> str:
        return tools.db_query(session_handle, sql, max_tokens=max_tokens)

    @server.tool(name="dap_threads", description="List threads on the attached debug adapter.")
    def dap_threads(session_handle: str, max_tokens: int | None = None) -> str:
        return tools.dap_threads(session_handle, max_tokens=max_tokens)

    @server.tool(
        name="dap_stack", description="Show the inspect-only debug stack with file:line frames."
    )
    def dap_stack(
        session_handle: str, thread_id: int | None = None, max_tokens: int | None = None
    ) -> str:
        return tools.dap_stack(session_handle, thread_id, max_tokens=max_tokens)

    @server.tool(name="dap_variables", description="Show variables for one debug stack frame.")
    def dap_variables(
        session_handle: str, frame_index: int = 0, max_tokens: int | None = None
    ) -> str:
        return tools.dap_variables(session_handle, frame_index, max_tokens=max_tokens)

    @server.tool(
        name="dap_evaluate", description="Evaluate a watch expression in the attached debugger."
    )
    def dap_evaluate(
        session_handle: str,
        expression: str,
        frame_index: int = 0,
        max_tokens: int | None = None,
    ) -> str:
        return tools.dap_evaluate(session_handle, expression, frame_index, max_tokens=max_tokens)

    return server


def run_stdio_server() -> None:
    logging.basicConfig(level=logging.INFO)
    server = create_mcp_server()
    logger.info("Starting sessionattach MCP server on stdio")
    server.run(transport="stdio")
