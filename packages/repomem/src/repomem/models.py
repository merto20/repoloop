"""Event schemas for append-only project memory."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

MemoryKind = Literal["decision", "gotcha", "failed_attempt", "fix", "convention"]
MemoryStatus = Literal["active", "superseded", "obsolete"]
ResolveStatus = Literal["superseded", "obsolete"]

KINDS: tuple[MemoryKind, ...] = (
    "decision",
    "gotcha",
    "failed_attempt",
    "fix",
    "convention",
)


class MemoryEvent(BaseModel):
    """One append-only memory record."""

    id: str
    ts: str
    kind: MemoryKind
    status: MemoryStatus = "active"
    title: str
    text: str
    paths: list[str] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    supersedes: str | None = None
