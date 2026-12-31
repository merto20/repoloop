"""Reject non-read-only SQL before it reaches an attached database."""

from __future__ import annotations

import re

from sessionattach.models import SessionAttachError

_COMMENT_RE = re.compile(r"(--[^\n]*|/\*.*?\*/)", re.DOTALL)
_WRITE_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE|ATTACH|"
    r"DETACH|REPLACE|MERGE|CALL|EXEC|EXECUTE|COPY|VACUUM|REINDEX|INTO)\b",
    re.IGNORECASE,
)
_ALLOWED_START = re.compile(r"^(SELECT|SHOW|EXPLAIN|WITH|PRAGMA)\b", re.IGNORECASE)


def normalize_sql(sql: str) -> str:
    stripped = _COMMENT_RE.sub(" ", sql).strip()
    if stripped.endswith(";"):
        stripped = stripped[:-1].strip()
    return stripped


def ensure_readonly_sql(sql: str) -> str:
    normalized = normalize_sql(sql)
    if not normalized:
        raise SessionAttachError("SQL query is empty.")
    if ";" in normalized:
        raise SessionAttachError("db_query accepts a single read-only statement.")
    if not _ALLOWED_START.match(normalized):
        raise SessionAttachError(
            "db_query accepts only SELECT, SHOW, EXPLAIN, WITH ... SELECT, or PRAGMA."
        )
    if _WRITE_RE.search(normalized):
        raise SessionAttachError("db_query rejected a write or multi-effect statement.")
    if normalized.upper().startswith("WITH") and not re.search(
        r"\bSELECT\b", normalized, re.IGNORECASE
    ):
        raise SessionAttachError("WITH queries must end in a SELECT.")
    return normalized
