"""SQLite index plus content-addressed blobs for localcache."""

from __future__ import annotations

import hashlib
import sqlite3
import time
import uuid
from pathlib import Path

from localcache.models import CacheEntry, LocalCacheError
from localcache.paths import blobs_dir, index_path, session_ttl_secs

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    handle TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    source TEXT NOT NULL,
    path TEXT,
    file_sha256 TEXT,
    session_id TEXT,
    task_id TEXT,
    summary TEXT NOT NULL,
    tokens INTEGER NOT NULL,
    created REAL NOT NULL,
    accessed REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entries_session ON entries(session_id);
CREATE INDEX IF NOT EXISTS idx_entries_task ON entries(task_id);
CREATE INDEX IF NOT EXISTS idx_entries_path ON entries(path);
CREATE INDEX IF NOT EXISTS idx_entries_sha ON entries(sha256);
CREATE TABLE IF NOT EXISTS runtime (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
"""


def content_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def summarize(text: str, *, limit: int = 120) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            if len(stripped) <= limit:
                return stripped
            return stripped[: limit - 1] + "…"
    return "(empty)"


class CacheStore:
    """Persist handles, metadata, and immutable blobs."""

    def __init__(
        self,
        db_path: Path | None = None,
        blob_root: Path | None = None,
        *,
        ttl_secs: float | None = None,
    ) -> None:
        self.db_path = db_path or index_path()
        self.blob_root = blob_root or blobs_dir()
        self.ttl_secs = session_ttl_secs() if ttl_secs is None else ttl_secs
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.blob_root.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def purge_expired(self, now: float | None = None) -> int:
        cutoff = (now if now is not None else time.time()) - self.ttl_secs
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM entries WHERE accessed < ?", (cutoff,))
            removed = cur.rowcount
        self._drop_orphan_blobs()
        return removed

    def put(
        self,
        text: str,
        *,
        source: str,
        path: str | None,
        file_digest: str | None,
        session_id: str | None,
        task_id: str | None,
        tokens: int,
        now: float | None = None,
    ) -> CacheEntry:
        self.purge_expired(now)
        stamp = now if now is not None else time.time()
        digest = content_sha256(text)
        existing = self._find_duplicate(digest, session_id, path)
        if existing is not None:
            self._touch(existing.handle, stamp)
            refreshed = self._fetch(existing.handle)
            if refreshed is None:
                raise LocalCacheError("Cache entry disappeared during put.")
            return refreshed
        blob = self.blob_root / digest
        if not blob.is_file():
            blob.write_text(text, encoding="utf-8")
        handle = "lc_" + uuid.uuid4().hex[:12]
        entry = CacheEntry(
            handle=handle,
            sha256=digest,
            source=source,
            path=path,
            file_sha256=file_digest,
            session_id=session_id,
            task_id=task_id,
            summary=summarize(text),
            tokens=tokens,
            created=stamp,
            accessed=stamp,
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO entries (
                    handle, sha256, source, path, file_sha256, session_id, task_id,
                    summary, tokens, created, accessed
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.handle,
                    entry.sha256,
                    entry.source,
                    entry.path,
                    entry.file_sha256,
                    entry.session_id,
                    entry.task_id,
                    entry.summary,
                    entry.tokens,
                    entry.created,
                    entry.accessed,
                ),
            )
        return entry

    def get_entry(self, handle: str, *, touch: bool = True) -> CacheEntry | None:
        self.purge_expired()
        entry = self._fetch(handle)
        if entry is None:
            return None
        if touch:
            stamp = time.time()
            self._touch(handle, stamp)
            return self._fetch(handle)
        return entry

    def read_blob(self, sha256: str) -> str:
        blob = self.blob_root / sha256
        if not blob.is_file():
            raise LocalCacheError(f"Missing blob for `{sha256}`.")
        return blob.read_text(encoding="utf-8")

    def list_entries(
        self, *, session_id: str | None = None, task_id: str | None = None
    ) -> list[CacheEntry]:
        self.purge_expired()
        clauses: list[str] = []
        params: list[str] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if task_id:
            clauses.append("task_id = ?")
            params.append(task_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM entries {where} ORDER BY accessed DESC",
                params,
            ).fetchall()
        return [_row_to_entry(row) for row in rows]

    def invalidate(self, path: str | None = None) -> int:
        self.purge_expired()
        with self._connect() as conn:
            if path:
                cur = conn.execute("DELETE FROM entries WHERE path = ?", (path,))
                removed = cur.rowcount
            else:
                stale_handles = [
                    entry.handle
                    for entry in self._all_entries()
                    if entry.path and path_is_stale(entry)
                ]
                if not stale_handles:
                    return 0
                placeholders = ",".join("?" for _ in stale_handles)
                cur = conn.execute(
                    f"DELETE FROM entries WHERE handle IN ({placeholders})",
                    stale_handles,
                )
                removed = cur.rowcount
        self._drop_orphan_blobs()
        return removed

    def counts(self) -> tuple[int, int]:
        self.purge_expired()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(tokens), 0) AS tokens FROM entries"
            ).fetchone()
        return int(row["n"]), int(row["tokens"])

    def bump(self, key: str, amount: int = 1) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runtime (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = value + excluded.value
                """,
                (key, amount),
            )

    def runtime_stats(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM runtime").fetchall()
        stats = {"hits": 0, "misses": 0, "tokens_returned": 0, "tokens_stored": 0}
        for row in rows:
            stats[str(row["key"])] = int(row["value"])
        return stats

    def _all_entries(self) -> list[CacheEntry]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM entries").fetchall()
        return [_row_to_entry(row) for row in rows]

    def _fetch(self, handle: str) -> CacheEntry | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM entries WHERE handle = ?", (handle,)).fetchone()
        return _row_to_entry(row) if row is not None else None

    def _find_duplicate(
        self, digest: str, session_id: str | None, path: str | None
    ) -> CacheEntry | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM entries
                WHERE sha256 = ? AND IFNULL(session_id, '') = IFNULL(?, '')
                  AND IFNULL(path, '') = IFNULL(?, '')
                ORDER BY accessed DESC LIMIT 1
                """,
                (digest, session_id, path),
            ).fetchone()
        return _row_to_entry(row) if row is not None else None

    def _touch(self, handle: str, stamp: float) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE entries SET accessed = ? WHERE handle = ?", (stamp, handle))

    def _drop_orphan_blobs(self) -> None:
        with self._connect() as conn:
            live = {row["sha256"] for row in conn.execute("SELECT DISTINCT sha256 FROM entries")}
        for blob in self.blob_root.glob("*"):
            if blob.is_file() and blob.name not in live:
                blob.unlink()


def path_is_stale(entry: CacheEntry) -> bool:
    if not entry.path:
        return False
    current = file_sha256(Path(entry.path))
    if entry.file_sha256 is None:
        return current is not None
    return current != entry.file_sha256


def _row_to_entry(row: sqlite3.Row) -> CacheEntry:
    return CacheEntry(
        handle=str(row["handle"]),
        sha256=str(row["sha256"]),
        source=str(row["source"]),
        path=str(row["path"]) if row["path"] is not None else None,
        file_sha256=str(row["file_sha256"]) if row["file_sha256"] is not None else None,
        session_id=str(row["session_id"]) if row["session_id"] is not None else None,
        task_id=str(row["task_id"]) if row["task_id"] is not None else None,
        summary=str(row["summary"]),
        tokens=int(row["tokens"]),
        created=float(row["created"]),
        accessed=float(row["accessed"]),
    )
