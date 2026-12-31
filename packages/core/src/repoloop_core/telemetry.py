"""SQLite session telemetry shared by workspace CLIs and MCP servers."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    session_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    operation TEXT NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    truncated INTEGER NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_calls_session ON calls(session_id, tool);
"""


@dataclass(frozen=True)
class ToolTotals:
    tool: str
    calls: int
    input_tokens: int
    output_tokens: int
    truncated: int


@dataclass(frozen=True)
class SessionTotals:
    session_id: str
    calls: int
    input_tokens: int
    output_tokens: int
    truncated: int
    tools: tuple[ToolTotals, ...]


class SessionTelemetry:
    """Append-only per-session call log stored in a local SQLite file."""

    def __init__(self, path: Path, session_id: str) -> None:
        self.path = path
        self.session_id = session_id
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def record(
        self,
        *,
        tool: str,
        operation: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        truncated: bool = False,
        detail: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO calls (
                    ts, session_id, tool, operation,
                    input_tokens, output_tokens, truncated, detail
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    time.time(),
                    self.session_id,
                    tool,
                    operation,
                    input_tokens,
                    output_tokens,
                    int(truncated),
                    detail,
                ),
            )

    def totals(self, session_id: str | None = None) -> SessionTotals:
        sid = session_id or self.session_id
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS calls,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(truncated), 0) AS truncated
                FROM calls
                WHERE session_id = ?
                """,
                (sid,),
            ).fetchone()
            tool_rows = conn.execute(
                """
                SELECT
                    tool,
                    COUNT(*) AS calls,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(truncated), 0) AS truncated
                FROM calls
                WHERE session_id = ?
                GROUP BY tool
                ORDER BY tool
                """,
                (sid,),
            ).fetchall()
        tools = tuple(
            ToolTotals(
                tool=item["tool"],
                calls=item["calls"],
                input_tokens=item["input_tokens"],
                output_tokens=item["output_tokens"],
                truncated=item["truncated"],
            )
            for item in tool_rows
        )
        return SessionTotals(
            session_id=sid,
            calls=row["calls"],
            input_tokens=row["input_tokens"],
            output_tokens=row["output_tokens"],
            truncated=row["truncated"],
            tools=tools,
        )
