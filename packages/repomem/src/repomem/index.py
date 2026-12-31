"""Derived SQLite FTS5 index over active memory events."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from repomem.models import MemoryEvent
from repomem.paths import index_path
from repomem.store import MemoryStore

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    paths TEXT NOT NULL,
    symbols TEXT NOT NULL,
    tags TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
    title,
    text,
    paths,
    symbols,
    tags,
    content='events',
    content_rowid='rowid'
);
"""


class MemoryIndex:
    """Rebuild and query the derived memory index."""

    def __init__(self, repo: Path, store: MemoryStore | None = None) -> None:
        self.repo = repo.resolve()
        self.store = store or MemoryStore(self.repo)
        self.path = index_path(self.repo)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
        self.refresh()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def refresh(self) -> None:
        digest = _file_digest(self.store.path)
        with self._connect() as conn:
            current = conn.execute("SELECT value FROM meta WHERE key = 'digest'").fetchone()
            if current and current["value"] == digest:
                return
            conn.execute("DELETE FROM events")
            conn.execute("DELETE FROM events_fts")
            for event in self.store.active():
                conn.execute(
                    """
                    INSERT INTO events (id, kind, status, title, text, paths, symbols, tags)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.id,
                        event.kind,
                        event.status,
                        event.title,
                        event.text,
                        json.dumps(event.paths),
                        json.dumps(event.symbols),
                        json.dumps(event.tags),
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO events_fts (rowid, title, text, paths, symbols, tags)
                    VALUES (
                        (SELECT rowid FROM events WHERE id = ?),
                        ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        event.id,
                        event.title,
                        event.text,
                        " ".join(event.paths),
                        " ".join(event.symbols),
                        " ".join(event.tags),
                    ),
                )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('digest', ?)",
                (digest,),
            )

    def recall(
        self,
        query: str,
        *,
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
        kinds: list[str] | None = None,
        limit: int = 5,
    ) -> list[MemoryEvent]:
        self.refresh()
        match = _fts_query(query)
        clauses: list[str] = []
        params: list[object] = []
        if match:
            clauses.append("events_fts MATCH ?")
            params.append(match)
        sql = """
            SELECT e.*
            FROM events e
        """
        if match:
            sql += " JOIN events_fts ON events_fts.rowid = e.rowid"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY e.id DESC"
        with self._connect() as conn:
            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                rows = []
        events = [_event_from_row(row) for row in rows]
        events = _filter(events, paths=paths, symbols=symbols, kinds=kinds)
        return events[: max(1, min(limit, 20))]

    def precheck(
        self,
        *,
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
    ) -> list[MemoryEvent]:
        self.refresh()
        events = [
            event for event in self.store.active() if event.kind in {"gotcha", "failed_attempt"}
        ]
        return _filter(events, paths=paths, symbols=symbols, kinds=None)


def _event_from_row(row: sqlite3.Row) -> MemoryEvent:
    return MemoryEvent(
        id=row["id"],
        ts="",
        kind=row["kind"],
        status=row["status"],
        title=row["title"],
        text=row["text"],
        paths=json.loads(row["paths"]),
        symbols=json.loads(row["symbols"]),
        tags=json.loads(row["tags"]),
    )


def _filter(
    events: list[MemoryEvent],
    *,
    paths: list[str] | None,
    symbols: list[str] | None,
    kinds: list[str] | None,
) -> list[MemoryEvent]:
    wanted_paths = {item.strip() for item in paths or [] if item.strip()}
    wanted_symbols = {item.strip() for item in symbols or [] if item.strip()}
    wanted_kinds = {item.strip() for item in kinds or [] if item.strip()}
    filtered: list[MemoryEvent] = []
    for event in events:
        if wanted_kinds and event.kind not in wanted_kinds:
            continue
        if wanted_paths and not wanted_paths.intersection(event.paths):
            continue
        if wanted_symbols and not wanted_symbols.intersection(event.symbols):
            continue
        filtered.append(event)
    return filtered


def _fts_query(query: str) -> str:
    tokens = _TOKEN_RE.findall(query)
    return " OR ".join(tokens)


def _file_digest(path: Path) -> str:
    if not path.is_file():
        return "missing"
    return hashlib.sha256(path.read_bytes()).hexdigest()
