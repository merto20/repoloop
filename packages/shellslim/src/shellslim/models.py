"""Shared result types for command classification and compression."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Location:
    path: str
    line: int | None = None
    column: int | None = None

    def render(self) -> str:
        if self.line is None:
            return self.path
        if self.column is None:
            return f"{self.path}:{self.line}"
        return f"{self.path}:{self.line}:{self.column}"


@dataclass
class ParsedOutput:
    category: str
    summary: str
    body_lines: list[str] = field(default_factory=list)
    locations: list[Location] = field(default_factory=list)
    passed: bool = False


@dataclass(frozen=True)
class CompressResult:
    text: str
    category: str
    raw_tokens: int
    compact_tokens: int
    truncated: bool
    spill_path: str | None
    locations: tuple[Location, ...]
