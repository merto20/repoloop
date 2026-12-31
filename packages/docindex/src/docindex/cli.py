"""CLI for syncing, querying, and serving local dependency docs."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from docindex.indexer import add_local_docs, add_remote_docs, sync_repo
from docindex.mcp_server import run_stdio_server
from docindex.paths import telemetry_path
from docindex.store import DocStore
from docindex.toolbox import DocIndexToolbox
from repoloop_core.stats import format_session_stats
from repoloop_core.telemetry import SessionTelemetry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="docindex")
    sub = parser.add_subparsers(dest="command")

    sync = sub.add_parser("sync", help="Index repo dependencies from .venv / node_modules")
    sync.add_argument("--repo", default=".", help="Repository root")

    add = sub.add_parser("add", help="Add local, GitHub, llms.txt, or URL docs")
    add.add_argument("target", help="Local path, library_id, or url:...")
    add.add_argument("--name")
    add.add_argument("--version", default="0")
    add.add_argument("--github")
    add.add_argument("--tag")
    add.add_argument("--docs-path", default="docs")

    query = sub.add_parser("query", help="Search one library")
    query.add_argument("library_id")
    query.add_argument("query")
    query.add_argument("--kind", default="all")
    query.add_argument("--limit", type=int, default=4)
    query.add_argument("--max-tokens", type=int, default=800)

    sig = sub.add_parser("sig", help="Look up an API signature")
    sig.add_argument("library_id")
    sig.add_argument("symbol")
    sig.add_argument("--max-tokens", type=int, default=250)

    listed = sub.add_parser("list", help="List indexed libraries")
    listed.add_argument("--repo")

    stats = sub.add_parser("stats", help="Show session telemetry")
    stats.add_argument("--session", action="store_true")

    sub.add_parser("mcp", help="Run the stdio MCP server")

    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if not args.command:
        parser.print_help()
        return 0
    if args.command == "sync":
        return _sync(args.repo)
    if args.command == "add":
        return _add(args)
    if args.command == "query":
        print(
            DocIndexToolbox().query_docs(
                args.library_id,
                args.query,
                kind=args.kind,
                limit=args.limit,
                max_tokens=args.max_tokens,
            )
        )
        return 0
    if args.command == "sig":
        print(
            DocIndexToolbox().get_api_signature(
                args.library_id, args.symbol, max_tokens=args.max_tokens
            )
        )
        return 0
    if args.command == "list":
        print(DocIndexToolbox().list_libraries(repo_path=args.repo))
        return 0
    if args.command == "stats":
        telemetry = SessionTelemetry(telemetry_path(), "default")
        print(format_session_stats(telemetry.totals(), title="docindex session"))
        return 0
    if args.command == "mcp":
        run_stdio_server()
        return 0
    parser.print_help()
    return 1


def _sync(repo: str) -> int:
    indexed = sync_repo(Path(repo), DocStore())
    if not indexed:
        print("No libraries indexed. Check lockfiles and .venv / node_modules.")
        return 1
    for library in indexed:
        print(f"{library.library_id}  chunks={library.chunk_count}")
    print(f"Indexed {len(indexed)} libraries.")
    return 0


def _add(args: argparse.Namespace) -> int:
    store = DocStore()
    target = args.target
    if args.github:
        if not args.tag:
            print("--github requires --tag")
            return 1
        library = add_remote_docs(
            store,
            library_id=target,
            github=args.github,
            tag=args.tag,
            docs_path=args.docs_path,
        )
    elif target.startswith("url:"):
        if not args.name:
            print("url: sources require --name")
            return 1
        library_id = f"url:{args.name}@{args.version}"
        library = add_remote_docs(store, library_id=library_id, url=target[4:])
    else:
        path = Path(target)
        if not path.exists():
            print(f"Path not found: {target}")
            return 1
        if not args.name:
            print("local sources require --name")
            return 1
        library = add_local_docs(store, path, name=args.name, version=args.version)
    print(f"{library.library_id}  chunks={library.chunk_count}")
    return 0
