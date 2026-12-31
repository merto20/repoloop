"""Unified session telemetry across repoloop, shellslim, docindex, repomem, sessionattach, and localcache."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

from repoloop_core.telemetry import SessionTelemetry


@dataclass(frozen=True)
class ToolReport:
    name: str
    calls: int
    input_tokens: int
    output_tokens: int
    truncated: int
    detail: str


def suite_stats(repo: Path) -> str:
    reports = [
        _repoloop_report(repo),
        _sqlite_report(
            "shellslim",
            _shellslim_telemetry(),
            savings=True,
        ),
        _sqlite_report("docindex", _docindex_telemetry()),
        _sqlite_report("repomem", _repomem_telemetry(repo)),
        _sqlite_report("sessionattach", _sessionattach_telemetry()),
        _sqlite_report("localcache", _localcache_telemetry(), savings=True),
    ]
    lines = ["Suite session"]
    total_calls = sum(item.calls for item in reports)
    lines.append(f"Calls: {total_calls:,}")
    for item in reports:
        lines.append(
            f"{item.name}: {item.calls:,} calls, "
            f"{item.output_tokens:,} output tokens, "
            f"{item.truncated:,} truncations"
        )
        if item.detail:
            lines.append(f"  {item.detail}")
    missing = [item.name for item in reports if item.calls == 0]
    if missing:
        lines.append("Missing: " + ", ".join(missing))
    else:
        lines.append("All tools fired.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="suite-stats")
    parser.add_argument("--session", action="store_true")
    parser.add_argument("--repo", default=".")
    args = parser.parse_args(argv)
    print(suite_stats(Path(args.repo)))
    return 0


def _repoloop_report(repo: Path) -> ToolReport:
    cache = Path(os.environ.get("REPOLOOP_CACHE_DIR", Path.home() / ".cache" / "repoloop"))
    checkout = hashlib.sha256(bytes(repo.resolve())).hexdigest()
    path = cache.expanduser() / "telemetry" / f"{checkout}.json"
    if not path.is_file():
        return ToolReport("repoloop", 0, 0, 0, 0, "no MCP session recorded")
    data = json.loads(path.read_text(encoding="utf-8"))
    total = data.get("total") or {}
    tools = data.get("tools") or {}
    fired = ", ".join(sorted(tools))
    return ToolReport(
        "repoloop",
        int(total.get("calls") or 0),
        0,
        int(total.get("tokens") or 0),
        int(data.get("truncated") or 0),
        f"tools: {fired}" if fired else "",
    )


def _sqlite_report(name: str, path: Path, *, savings: bool = False) -> ToolReport:
    if not path.is_file():
        return ToolReport(name, 0, 0, 0, 0, "no session recorded")
    totals = SessionTelemetry(path, "default").totals()
    detail = ""
    if savings and totals.input_tokens:
        saved = max(0, totals.input_tokens - totals.output_tokens)
        pct = round(100 * saved / totals.input_tokens)
        detail = (
            f"raw {totals.input_tokens:,} -> compact {totals.output_tokens:,} tokens ({pct}% saved)"
        )
    elif totals.tools:
        detail = "tools: " + ", ".join(item.tool for item in totals.tools)
    return ToolReport(
        name,
        totals.calls,
        totals.input_tokens,
        totals.output_tokens,
        totals.truncated,
        detail,
    )


def _shellslim_telemetry() -> Path:
    override = os.environ.get("SHELLSLIM_CACHE_DIR")
    root = Path(override) if override else Path.home() / ".cache" / "shellslim"
    return root / "telemetry.sqlite"


def _docindex_telemetry() -> Path:
    override = os.environ.get("DOCINDEX_CACHE_DIR")
    root = Path(override).expanduser() if override else Path.home() / ".cache" / "docindex"
    return root / "telemetry.sqlite"


def _repomem_telemetry(repo: Path) -> Path:
    override = os.environ.get("REPOMEM_CACHE_DIR")
    root = Path(override).expanduser() if override else Path.home() / ".cache" / "repomem"
    digest = hashlib.sha256(str(repo.resolve()).encode("utf-8")).hexdigest()[:16]
    return root / digest / "telemetry.sqlite"


def _sessionattach_telemetry() -> Path:
    override = os.environ.get("SESSIONATTACH_CACHE_DIR")
    root = Path(override).expanduser() if override else Path.home() / ".cache" / "sessionattach"
    return root / "telemetry.sqlite"


def _localcache_telemetry() -> Path:
    override = os.environ.get("LOCALCACHE_CACHE_DIR")
    root = Path(override).expanduser() if override else Path.home() / ".cache" / "localcache"
    return root / "telemetry.sqlite"
