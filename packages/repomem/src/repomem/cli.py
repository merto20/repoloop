"""CLI for project memory, spec briefs, and the MCP server."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from repoloop_core.stats import format_session_stats
from repoloop_core.telemetry import SessionTelemetry
from repomem.mcp_server import run_stdio_server
from repomem.paths import telemetry_path
from repomem.toolbox import RepoMemToolbox


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="repomem")
    parser.add_argument("--repo", default=".", help="Repository root")
    sub = parser.add_subparsers(dest="command")

    add = sub.add_parser("add", help="Append a memory event")
    add.add_argument("--kind", required=True)
    add.add_argument("--title", required=True)
    add.add_argument("--text", required=True)
    add.add_argument("--path", action="append", default=[])
    add.add_argument("--symbol", action="append", default=[])
    add.add_argument("--tag", action="append", default=[])
    add.add_argument("--supersedes")

    search = sub.add_parser("search", help="Recall matching memories")
    search.add_argument("query")
    search.add_argument("--path", action="append", default=[])
    search.add_argument("--symbol", action="append", default=[])
    search.add_argument("--kind", action="append", default=[])

    precheck = sub.add_parser("precheck", help="Show active gotchas for paths or symbols")
    precheck.add_argument("--path", action="append", default=[])
    precheck.add_argument("--symbol", action="append", default=[])

    catalog = sub.add_parser("catalog", help="List active memory titles by kind")
    catalog.add_argument("--max-tokens", type=int, default=None)

    audit = sub.add_parser("audit", help="Report stale, duplicate, or repeated memories")
    audit.add_argument(
        "--apply", action="store_true", help="Mark stale path/symbol events obsolete"
    )

    reflect = sub.add_parser("reflect", help="Write a filtered reflection note")
    reflect.add_argument("--kind", required=True)
    reflect.add_argument("--title", required=True)
    reflect.add_argument("--text", required=True)
    reflect.add_argument("--path", action="append", default=[])
    reflect.add_argument("--symbol", action="append", default=[])
    reflect.add_argument("--tag", action="append", default=[])

    mine = sub.add_parser("mine", help="Propose memories from Cursor or Copilot transcripts")
    mine.add_argument("--transcripts", default=None, help="Transcript directory")
    mine.add_argument("--write", action="append", default=[], help="Candidate id to persist")

    brief = sub.add_parser("brief", help="Build a ticket or spec brief")
    brief.add_argument("ref")

    sub.add_parser("list", help="List open specs and issues")
    sub.add_parser("stats", help="Show memory and session stats")

    mcp = sub.add_parser("mcp", help="Run the stdio MCP server")
    mcp.add_argument("--repo", default=None)

    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    repo = Path(args.repo).resolve()
    if not args.command:
        parser.print_help()
        return 0
    if args.command == "mcp":
        run_stdio_server(Path(args.repo).resolve() if args.repo else repo)
        return 0
    tools = RepoMemToolbox(repo)
    if args.command == "add":
        print(
            tools.remember(
                args.kind,
                args.title,
                args.text,
                paths=args.path,
                symbols=args.symbol,
                tags=args.tag,
                supersedes=args.supersedes,
            )
        )
        return 0
    if args.command == "search":
        print(
            tools.recall(
                args.query,
                paths=args.path or None,
                symbols=args.symbol or None,
                kinds=args.kind or None,
            )
        )
        return 0
    if args.command == "precheck":
        print(tools.precheck(paths=args.path or None, symbols=args.symbol or None))
        return 0
    if args.command == "catalog":
        print(tools.catalog(max_tokens=args.max_tokens))
        return 0
    if args.command == "audit":
        print(tools.audit(apply=args.apply))
        return 0
    if args.command == "reflect":
        print(
            tools.reflect(
                args.kind,
                args.title,
                args.text,
                paths=args.path,
                symbols=args.symbol,
                tags=args.tag,
            )
        )
        return 0
    if args.command == "mine":
        print(tools.mine(transcripts_dir=args.transcripts, write_ids=args.write or None))
        return 0
    if args.command == "brief":
        print(tools.get_ticket_brief(args.ref))
        return 0
    if args.command == "list":
        print(tools.list_open_specs())
        return 0
    if args.command == "stats":
        print(tools.memory_stats())
        telemetry = SessionTelemetry(telemetry_path(repo), "default")
        print(format_session_stats(telemetry.totals(), title="repomem session"))
        return 0
    parser.print_help()
    return 1
