"""Shared docindex records."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Dependency:
    ecosystem: str
    name: str
    version: str

    @property
    def library_id(self) -> str:
        return f"{self.ecosystem}:{self.name}@{self.version}"


@dataclass(frozen=True)
class Library:
    library_id: str
    ecosystem: str
    name: str
    version: str
    source_type: str
    source_uri: str
    indexed_at: float
    chunk_count: int = 0


@dataclass(frozen=True)
class Chunk:
    library_id: str
    page_path: str
    heading_path: str
    symbol: str
    kind: str
    content: str
    token_count: int


@dataclass(frozen=True)
class SearchHit:
    library_id: str
    page_path: str
    heading_path: str
    symbol: str
    kind: str
    content: str
    token_count: int
    rank: float
