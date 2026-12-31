"""Attach to a local database proxy or already-exported DSN for read-only queries."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from sessionattach.config import SessionAttachConfig
from sessionattach.models import Kind, SessionAttachError, Target
from sessionattach.sqlguard import ensure_readonly_sql

POSTGRES_HINT = (
    "PostgreSQL attach requires psycopg. Install the extra with: "
    "uv sync --package repoloop-attach --extra postgres"
)
DB_START_HINT = (
    "Start a local database proxy or export a local DATABASE_URL first, "
    "for example Cloud SQL Auth Proxy on 127.0.0.1 or sqlite:///path/to/app.db."
)


@dataclass
class DbState:
    url: str
    engine: str
    connection: Any


class DbBackend:
    kind: Kind = "db"

    def __init__(self, config: SessionAttachConfig) -> None:
        self.config = config

    def list_targets(self) -> list[Target]:
        targets: list[Target] = []
        for url in self._candidate_urls():
            if not self.config.db_allowed(url):
                continue
            engine = _engine_for(url)
            targets.append(Target(kind="db", target_id=url, title=engine, detail=_redact(url)))
        return targets

    def attach(self, target_id: str) -> DbState:
        url = target_id
        if not self.config.db_allowed(url):
            raise SessionAttachError(
                f"Database `{_redact(url)}` is not an allowlisted local proxy or DSN. {DB_START_HINT}"
            )
        engine = _engine_for(url)
        if engine == "sqlite":
            path = _sqlite_path(url)
            if not path.is_file():
                raise SessionAttachError(f"SQLite database not found: {path}. {DB_START_HINT}")
            connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            connection.row_factory = sqlite3.Row
            return DbState(url=url, engine=engine, connection=connection)
        if engine == "postgres":
            try:
                import psycopg
            except ImportError as exc:
                raise SessionAttachError(POSTGRES_HINT) from exc
            try:
                connection = psycopg.connect(url, autocommit=True)
                connection.execute("SET default_transaction_read_only = on")
            except Exception as exc:
                raise SessionAttachError(
                    f"Could not attach to the local Postgres proxy. {DB_START_HINT}"
                ) from exc
            return DbState(url=url, engine=engine, connection=connection)
        raise SessionAttachError(f"Unsupported database engine for `{_redact(url)}`.")

    def detach(self, state: DbState) -> None:
        state.connection.close()

    def check_ready(self, state: DbState) -> str:
        self.query(state, "SELECT 1 AS ok")
        return f"ready {state.engine}"

    def schemas(self, state: DbState) -> str:
        if state.engine == "sqlite":
            rows = state.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
            names = [str(row[0]) for row in rows]
            return "tables:\n" + ("\n".join(names) if names else "(none)")
        rows = state.connection.execute(
            """
            SELECT table_schema, table_name
            FROM information_schema.tables
            WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
            ORDER BY table_schema, table_name
            """
        ).fetchall()
        lines = [f"{row[0]}.{row[1]}" for row in rows]
        return "tables:\n" + ("\n".join(lines) if lines else "(none)")

    def query(self, state: DbState, sql: str) -> str:
        statement = ensure_readonly_sql(sql)
        limit = self.config.db_row_limit
        if state.engine == "sqlite":
            cursor = state.connection.execute(statement)
            rows = cursor.fetchmany(limit + 1)
            columns = [item[0] for item in cursor.description or []]
        else:
            cursor = state.connection.execute(statement)
            rows = cursor.fetchmany(limit + 1)
            columns = [item.name for item in cursor.description or []]
        truncated = len(rows) > limit
        rows = rows[:limit]
        rendered = _render_rows(columns, rows)
        if truncated:
            rendered += f"\n... truncated to {limit} rows"
        return rendered

    def _candidate_urls(self) -> list[str]:
        urls = list(self.config.db_urls)
        return urls


def _engine_for(url: str) -> str:
    if url.startswith("sqlite:") or url.endswith(".db") or url.endswith(".sqlite"):
        return "sqlite"
    parsed = urlparse(url)
    if parsed.scheme in {"postgresql", "postgres", "pgsql"}:
        return "postgres"
    if Path(url).suffix in {".db", ".sqlite"}:
        return "sqlite"
    raise SessionAttachError(f"Unsupported database URL: {_redact(url)}")


def _sqlite_path(url: str) -> Path:
    if url.startswith("sqlite:///"):
        return Path(unquote(url.removeprefix("sqlite:///")))
    if url.startswith("sqlite://"):
        return Path(unquote(url.removeprefix("sqlite://")))
    return Path(url)


def _redact(url: str) -> str:
    parsed = urlparse(url)
    if parsed.password:
        netloc = parsed.netloc.replace(parsed.password, "***")
        return parsed._replace(netloc=netloc).geturl()
    return url


def _render_rows(columns: list[str], rows: list[Any]) -> str:
    if not columns:
        return "(no columns)"
    lines = [" | ".join(columns)]
    for row in rows:
        values = ["" if value is None else str(value) for value in row]
        lines.append(" | ".join(values))
    if len(lines) == 1:
        lines.append("(0 rows)")
    return "\n".join(lines)
