"""Global SQLite FTS5 registry for version-pinned library docs."""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

from docindex.models import Chunk, Library, SearchHit
from docindex.paths import registry_path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS libraries (
    id TEXT PRIMARY KEY,
    ecosystem TEXT NOT NULL,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_uri TEXT NOT NULL,
    indexed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    library_id TEXT NOT NULL,
    page_path TEXT NOT NULL,
    heading_path TEXT NOT NULL,
    symbol TEXT NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    token_count INTEGER NOT NULL,
    FOREIGN KEY (library_id) REFERENCES libraries(id) ON DELETE CASCADE
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    symbol,
    heading_path,
    content,
    content='chunks',
    content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, symbol, heading_path, content)
    VALUES (new.id, new.symbol, new.heading_path, new.content);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, symbol, heading_path, content)
    VALUES ('delete', old.id, old.symbol, old.heading_path, old.content);
END;
CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, symbol, heading_path, content)
    VALUES ('delete', old.id, old.symbol, old.heading_path, old.content);
    INSERT INTO chunks_fts(rowid, symbol, heading_path, content)
    VALUES (new.id, new.symbol, new.heading_path, new.content);
END;
"""

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


class DocStore:
    """Read-write access to the local documentation registry."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or registry_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def replace_library(
        self,
        library: Library,
        chunks: list[Chunk],
    ) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM chunks WHERE library_id = ?", (library.library_id,))
            conn.execute("DELETE FROM libraries WHERE id = ?", (library.library_id,))
            conn.execute(
                """
                INSERT INTO libraries (
                    id, ecosystem, name, version, source_type, source_uri, indexed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    library.library_id,
                    library.ecosystem,
                    library.name,
                    library.version,
                    library.source_type,
                    library.source_uri,
                    library.indexed_at or time.time(),
                ),
            )
            conn.executemany(
                """
                INSERT INTO chunks (
                    library_id, page_path, heading_path, symbol, kind, content, token_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        chunk.library_id,
                        chunk.page_path,
                        chunk.heading_path,
                        chunk.symbol,
                        chunk.kind,
                        chunk.content,
                        chunk.token_count,
                    )
                    for chunk in chunks
                ],
            )

    def get_library(self, library_id: str) -> Library | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT l.*, COUNT(c.id) AS chunk_count
                FROM libraries l
                LEFT JOIN chunks c ON c.library_id = l.id
                WHERE l.id = ?
                GROUP BY l.id
                """,
                (library_id,),
            ).fetchone()
        return _library_from_row(row) if row else None

    def find_libraries(
        self,
        name: str,
        *,
        ecosystem: str | None = None,
        version: str | None = None,
    ) -> list[Library]:
        clauses = ["lower(l.name) = lower(?)"]
        params: list[object] = [name]
        if ecosystem:
            clauses.append("l.ecosystem = ?")
            params.append(ecosystem)
        if version:
            clauses.append("l.version = ?")
            params.append(version)
        sql = f"""
            SELECT l.*, COUNT(c.id) AS chunk_count
            FROM libraries l
            LEFT JOIN chunks c ON c.library_id = l.id
            WHERE {" AND ".join(clauses)}
            GROUP BY l.id
            ORDER BY l.indexed_at DESC
        """
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_library_from_row(row) for row in rows]

    def list_libraries(self) -> list[Library]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT l.*, COUNT(c.id) AS chunk_count
                FROM libraries l
                LEFT JOIN chunks c ON c.library_id = l.id
                GROUP BY l.id
                ORDER BY l.ecosystem, l.name, l.version
                """
            ).fetchall()
        return [_library_from_row(row) for row in rows]

    def query(
        self,
        library_id: str,
        query: str,
        *,
        kind: str = "all",
        limit: int = 4,
    ) -> list[SearchHit]:
        match = _fts_query(query)
        if not match:
            return []
        clauses = ["chunks_fts MATCH ?", "c.library_id = ?"]
        params: list[object] = [match, library_id]
        if kind != "all":
            clauses.append("c.kind = ?")
            params.append(kind)
        sql = f"""
            SELECT
                c.library_id, c.page_path, c.heading_path, c.symbol, c.kind,
                c.content, c.token_count,
                bm25(chunks_fts, 8.0, 4.0, 1.0) AS rank
            FROM chunks_fts
            JOIN chunks c ON c.id = chunks_fts.rowid
            WHERE {" AND ".join(clauses)}
            ORDER BY rank
            LIMIT ?
        """
        params.append(max(1, min(limit, 20)))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_hit_from_row(row) for row in rows]

    def get_signature(self, library_id: str, symbol: str) -> SearchHit | None:
        needle = symbol.strip()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    library_id, page_path, heading_path, symbol, kind,
                    content, token_count, 0.0 AS rank
                FROM chunks
                WHERE library_id = ? AND kind = 'api' AND lower(symbol) = lower(?)
                LIMIT 1
                """,
                (library_id, needle),
            ).fetchone()
            if row is None:
                row = conn.execute(
                    """
                    SELECT
                        library_id, page_path, heading_path, symbol, kind,
                        content, token_count, 0.0 AS rank
                    FROM chunks
                    WHERE library_id = ? AND kind = 'api'
                      AND lower(symbol) LIKE lower(?)
                    ORDER BY length(symbol)
                    LIMIT 1
                    """,
                    (library_id, f"%.{needle}"),
                ).fetchone()
        return _hit_from_row(row) if row else None


def _library_from_row(row: sqlite3.Row) -> Library:
    return Library(
        library_id=row["id"],
        ecosystem=row["ecosystem"],
        name=row["name"],
        version=row["version"],
        source_type=row["source_type"],
        source_uri=row["source_uri"],
        indexed_at=row["indexed_at"],
        chunk_count=int(row["chunk_count"]),
    )


def _hit_from_row(row: sqlite3.Row) -> SearchHit:
    return SearchHit(
        library_id=row["library_id"],
        page_path=row["page_path"],
        heading_path=row["heading_path"],
        symbol=row["symbol"],
        kind=row["kind"],
        content=row["content"],
        token_count=int(row["token_count"]),
        rank=float(row["rank"]),
    )


def _fts_query(query: str) -> str:
    tokens = _TOKEN_RE.findall(query)
    if not tokens:
        return ""
    return " OR ".join(tokens)
