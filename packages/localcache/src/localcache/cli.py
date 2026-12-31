"""CLI for the localcache MCP server and session stats."""

from __future__ import annotations

import argparse
import sys

from localcache.mcp_server import run_stdio_server
from localcache.toolbox import LocalCacheToolbox


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="localcache")
    sub = parser.add_subparsers(dest="command")

    put = sub.add_parser("put", help="Store text and print a handle")
    put.add_argument("text")
    put.add_argument("--source", required=True)
    put.add_argument("--path")
    put.add_argument("--session-id")
    put.add_argument("--task-id")
    put.add_argument("--max-tokens", type=int, default=800)

    get = sub.add_parser("get", help="Fetch a cached slice")
    get.add_argument("handle")
    get.add_argument("--from-line", type=int)
    get.add_argument("--max-tokens", type=int, default=800)

    listed = sub.add_parser("list", help="List cache handles")
    listed.add_argument("--session-id")
    listed.add_argument("--task-id")
    listed.add_argument("--max-tokens", type=int, default=800)

    sub.add_parser("mcp", help="Run the stdio MCP server")
    stats = sub.add_parser("stats", help="Show session telemetry")
    stats.add_argument("--session", action="store_true")

    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if not args.command:
        parser.print_help()
        return 0
    tools = LocalCacheToolbox()
    if args.command == "put":
        print(
            tools.cache_put(
                args.text,
                args.source,
                path=args.path,
                session_id=args.session_id,
                task_id=args.task_id,
                max_tokens=args.max_tokens,
            )
        )
        return 0
    if args.command == "get":
        print(tools.cache_get(args.handle, from_line=args.from_line, max_tokens=args.max_tokens))
        return 0
    if args.command == "list":
        print(
            tools.cache_list(
                session_id=args.session_id,
                task_id=args.task_id,
                max_tokens=args.max_tokens,
            )
        )
        return 0
    if args.command == "stats":
        print(tools.stats())
        return 0
    if args.command == "mcp":
        run_stdio_server()
        return 0
    parser.print_help()
    return 1
