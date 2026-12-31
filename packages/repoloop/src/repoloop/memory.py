"""Read-only access to optional `.repomem/events.jsonl` memory."""

from __future__ import annotations

import json
from pathlib import Path


def matching_memory_lines(
    repo_root: Path,
    memory_file: str | None,
    *,
    paths: list[str] | None = None,
    symbols: list[str] | None = None,
    limit: int = 3,
) -> list[str]:
    """Return up to `limit` active memory lines for the given targets."""
    if not memory_file:
        return []
    path = Path(memory_file)
    if not path.is_absolute():
        path = repo_root / path
    if not path.is_file():
        return []
    events = _load_events(path)
    superseded = {event.get("supersedes") for event in events if event.get("supersedes")}
    wanted_paths = {item for item in paths or [] if item}
    wanted_symbols = {item for item in symbols or [] if item}
    lines: list[str] = []
    for event in events:
        if event.get("status", "active") != "active":
            continue
        if event.get("id") in superseded:
            continue
        if event.get("kind") not in {"gotcha", "failed_attempt", "convention", "decision"}:
            continue
        event_paths = set(_string_list(event.get("paths")))
        event_symbols = set(_string_list(event.get("symbols")))
        if wanted_paths or wanted_symbols:
            path_hit = bool(wanted_paths and event_paths.intersection(wanted_paths))
            symbol_hit = bool(wanted_symbols and event_symbols.intersection(wanted_symbols))
            if not path_hit and not symbol_hit:
                continue
        title = str(event.get("title") or "").strip()
        text = str(event.get("text") or "").strip()
        lines.append(f"{event.get('id')} [{event.get('kind')}] {title}: {text}")
        if len(lines) >= limit:
            break
    return lines


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item)]


def _load_events(path: Path) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            events.append(payload)
    return events
