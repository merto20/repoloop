"""Stored cache entries and errors."""

from __future__ import annotations

from dataclasses import dataclass


class LocalCacheError(Exception):
    """Raised when a cache operation cannot complete."""


@dataclass(frozen=True)
class CacheEntry:
    handle: str
    sha256: str
    source: str
    path: str | None
    file_sha256: str | None
    session_id: str | None
    task_id: str | None
    summary: str
    tokens: int
    created: float
    accessed: float
