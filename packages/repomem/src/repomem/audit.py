"""Audit active memories against the working tree and optional repoloop symbols."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from repomem.models import MemoryEvent
from repomem.store import MemoryStore


@dataclass
class AuditFinding:
    kind: str
    event_id: str
    detail: str
    apply_obsolete: bool = False


@dataclass
class AuditReport:
    findings: list[AuditFinding] = field(default_factory=list)
    applied: list[str] = field(default_factory=list)

    def render(self) -> str:
        if not self.findings and not self.applied:
            return "No audit findings."
        lines: list[str] = []
        for item in self.findings:
            lines.append(f"{item.kind} {item.event_id}: {item.detail}")
        if self.applied:
            lines.append("applied: " + ", ".join(self.applied))
        return "\n".join(lines)


def audit_memories(repo: Path, store: MemoryStore, *, apply: bool = False) -> AuditReport:
    repo = repo.resolve()
    active = store.active()
    report = AuditReport()
    report.findings.extend(_stale_findings(repo, active))
    report.findings.extend(_duplicate_findings(active))
    report.findings.extend(_repeated_failure_findings(active))
    if apply:
        seen: set[str] = set()
        for item in report.findings:
            if not item.apply_obsolete or item.event_id in seen:
                continue
            store.resolve(item.event_id, status="obsolete", note=item.detail)
            report.applied.append(item.event_id)
            seen.add(item.event_id)
    return report


def _stale_findings(repo: Path, events: list[MemoryEvent]) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    indexed = _index_lookup(repo)
    for event in events:
        missing_paths = [path for path in event.paths if path and not (repo / path).exists()]
        for path in missing_paths:
            findings.append(
                AuditFinding(
                    kind="stale_path",
                    event_id=event.id,
                    detail=f"path `{path}` no longer exists",
                    apply_obsolete=True,
                )
            )
        live_paths = [path for path in event.paths if path and path not in missing_paths]
        for symbol in event.symbols:
            if not symbol:
                continue
            in_linked_file = bool(live_paths) and any(
                _symbol_present(repo, path, symbol, indexed) for path in live_paths
            )
            if in_linked_file or (not live_paths and _symbol_present(repo, "", symbol, indexed)):
                continue
            location = live_paths[0] if live_paths else "(no path)"
            exists_elsewhere = _symbol_present(repo, "", symbol, indexed)
            findings.append(
                AuditFinding(
                    kind="symbol_mismatch" if exists_elsewhere else "stale_symbol",
                    event_id=event.id,
                    detail=(
                        f"symbol `{symbol}` missing from `{location}`"
                        + ("; still present elsewhere in the repo" if exists_elsewhere else "")
                    ),
                    apply_obsolete=not exists_elsewhere,
                )
            )
    return findings


def _duplicate_findings(events: list[MemoryEvent]) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    for index, left in enumerate(events):
        for right in events[index + 1 :]:
            if left.kind != right.kind:
                continue
            if not _titles_overlap(left.title, right.title):
                continue
            if not _targets_overlap(left, right):
                continue
            findings.append(
                AuditFinding(
                    kind="duplicate",
                    event_id=left.id,
                    detail=f"near-duplicate of {right.id} (`{right.title}`)",
                )
            )
    return findings


def _repeated_failure_findings(events: list[MemoryEvent]) -> list[AuditFinding]:
    grouped: dict[tuple[str, str], list[MemoryEvent]] = defaultdict(list)
    for event in events:
        if event.kind != "failed_attempt":
            continue
        paths = event.paths or [""]
        for path in paths:
            grouped[(event.title.strip().casefold(), path)].append(event)
    findings: list[AuditFinding] = []
    for (title, path), items in grouped.items():
        if len(items) < 2:
            continue
        ids = ", ".join(item.id for item in items)
        location = path or "(no path)"
        findings.append(
            AuditFinding(
                kind="promote",
                event_id=items[0].id,
                detail=(
                    f"failed_attempt `{title}` repeated on `{location}` ({ids}); "
                    "encode it in a test, parser, or hook"
                ),
            )
        )
    return findings


def _titles_overlap(left: str, right: str) -> bool:
    a = left.strip().casefold()
    b = right.strip().casefold()
    return bool(a and b and (a == b or a in b or b in a))


def _targets_overlap(left: MemoryEvent, right: MemoryEvent) -> bool:
    if set(left.paths) & set(right.paths):
        return True
    if set(left.symbols) & set(right.symbols):
        return True
    return not left.paths and not left.symbols and not right.paths and not right.symbols


def _symbol_present(
    repo: Path,
    rel_path: str,
    symbol: str,
    indexed: dict[tuple[str, str], bool] | None,
) -> bool:
    if indexed is not None and indexed.get((rel_path, symbol)):
        return True
    if rel_path:
        path = repo / rel_path
        if path.is_file():
            try:
                return symbol in path.read_text(encoding="utf-8")
            except OSError:
                return False
        return False
    for path in repo.rglob("*"):
        if not path.is_file() or path.suffix not in {".py", ".ts", ".js", ".go", ".rs", ".md"}:
            continue
        try:
            if symbol in path.read_text(encoding="utf-8"):
                return True
        except OSError:
            continue
    return False


def _index_lookup(repo: Path) -> dict[tuple[str, str], bool] | None:
    try:
        from repoloop.config import load_config
        from repoloop.storage.builder import connect_lancedb
        from repoloop.storage.query import QueryEngine
    except ImportError:
        return None
    try:
        cfg = load_config(repo)
        db_path = cfg.local_db_path
        if db_path is None:
            lance_dir = repo / ".repoloop"
            candidates = sorted(lance_dir.glob("*.lance")) if lance_dir.is_dir() else []
            if not candidates:
                return None
            db_path = candidates[0]
        db = connect_lancedb(db_path)
        engine = QueryEngine(db)
    except Exception:
        return None

    found: dict[tuple[str, str], bool] = {}

    def lookup(rel_path: str, symbol: str) -> bool:
        key = (rel_path, symbol)
        if key in found:
            return found[key]
        try:
            hits = engine.find_exact_symbols(symbol, rel_path=rel_path or None)
        except Exception:
            hits = []
        found[key] = bool(hits)
        return found[key]

    # Materialize nothing up front; callers query through _symbol_present via membership.
    # Store a sentinel dict and wrap lookups by pre-filling on demand in _symbol_present.
    class _Lookup(dict[tuple[str, str], bool]):
        def get(self, key: tuple[str, str], default: bool | None = None) -> bool | None:  # type: ignore[override]
            rel_path, symbol = key
            if not symbol:
                return default
            return lookup(rel_path, symbol)

    return _Lookup()
