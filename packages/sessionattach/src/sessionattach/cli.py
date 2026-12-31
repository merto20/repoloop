"""CLI for listing live sessions and serving the sessionattach MCP."""

from __future__ import annotations

import argparse
import sys

from sessionattach.mcp_server import run_stdio_server
from sessionattach.toolbox import SessionAttachToolbox


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sessionattach")
    sub = parser.add_subparsers(dest="command")

    listed = sub.add_parser("list", help="List allowlisted live targets")
    listed.add_argument("--kind", choices=["chrome", "tmux", "db", "dap"])
    listed.add_argument("--max-tokens", type=int, default=800)

    sub.add_parser("mcp", help="Run the stdio MCP server")
    stats = sub.add_parser("stats", help="Show session telemetry")
    stats.add_argument("--session", action="store_true")

    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if not args.command:
        parser.print_help()
        return 0
    if args.command == "list":
        print(SessionAttachToolbox().list_targets(args.kind, max_tokens=args.max_tokens))
        return 0
    if args.command == "stats":
        print(SessionAttachToolbox().stats())
        return 0
    if args.command == "mcp":
        run_stdio_server()
        return 0
    parser.print_help()
    return 1
