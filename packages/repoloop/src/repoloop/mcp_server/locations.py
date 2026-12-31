"""Parse failure frames and resolve them to repo-relative locations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from repoloop.storage.query import SymbolHit, normalize_path_arg

LOCATION_RE = re.compile(r"^(?P<path>.+?):(?P<line>\d+)(?::(?P<column>\d+))?$")
FILE_LINE_RE = re.compile(r'File "(?P<path>[^"]+)", line (?P<line>\d+)')
ARROW_RE = re.compile(r"-->\s+(?P<path>\S+?):(?P<line>\d+):(?P<column>\d+)")
PYRIGHT_RE = re.compile(
    r"(?P<path>\S+?\.(?:py|pyi|ts|tsx|js|jsx|go|rs|java)):(?P<line>\d+):(?P<column>\d+)\s+-"
)
GENERIC_RE = re.compile(
    r"(?P<path>(?:[A-Za-z]:)?[\w./\\-]+\.(?:py|pyi|ts|tsx|js|jsx|mjs|cjs|go|rs|java|kt))"
    r":(?P<line>\d+)(?::(?P<column>\d+))?"
)
FAIL_RE = re.compile(
    r"^FAIL\s+(?P<path>(?:[A-Za-z]:)?[^\s:]+?\.(?:py|pyi|ts|tsx|js|jsx|mjs|cjs|go|rs|java|kt))"
    r"(?::(?P<line>\d+))?(?::(?P<column>\d+))?"
)


@dataclass(frozen=True)
class Frame:
    raw: str
    path: str
    line: int | None = None
    column: int | None = None


@dataclass(frozen=True)
class MappedFrame:
    frame: Frame
    rel_path: str | None
    symbol: SymbolHit | None
    status: str


def parse_location(value: str) -> Frame | None:
    text = value.strip().strip("`")
    if not text:
        return None
    match = LOCATION_RE.match(text)
    if match:
        return Frame(
            raw=text,
            path=match.group("path"),
            line=int(match.group("line")),
            column=int(match.group("column")) if match.group("column") else None,
        )
    if "/" in text or text.endswith((".py", ".ts", ".tsx", ".js", ".go", ".rs", ".java")):
        return Frame(raw=text, path=text)
    return None


def extract_frames(
    *,
    locations: list[str] | None = None,
    traceback_text: str | None = None,
) -> list[Frame]:
    frames: list[Frame] = []
    seen: set[tuple[str, int | None, int | None]] = set()

    def add(frame: Frame | None) -> None:
        if frame is None:
            return
        key = (frame.path, frame.line, frame.column)
        if key in seen:
            return
        seen.add(key)
        frames.append(frame)

    for item in locations or []:
        add(parse_location(item))

    if traceback_text:
        for raw in traceback_text.splitlines():
            line = raw.rstrip()
            for pattern in (FILE_LINE_RE, ARROW_RE, PYRIGHT_RE, FAIL_RE, GENERIC_RE):
                match = pattern.search(line)
                if not match:
                    continue
                groups = match.groupdict()
                add(
                    Frame(
                        raw=line.strip(),
                        path=groups["path"],
                        line=int(groups["line"]) if groups.get("line") else None,
                        column=int(groups["column"]) if groups.get("column") else None,
                    )
                )
                break
    return frames


def relativize_path(path: str, repo_root: Path) -> str | None:
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(repo_root.resolve()).as_posix()
        except (OSError, ValueError):
            return None
    norm = normalize_path_arg(path)
    if not norm or norm.startswith("../"):
        return None
    return norm


def enclosing_symbol(symbols: list[SymbolHit], line: int | None) -> SymbolHit | None:
    if not symbols:
        return None
    if line is None:
        return symbols[0]
    best: SymbolHit | None = None
    for symbol in symbols:
        if symbol.start_line <= line <= symbol.end_line and (
            best is None
            or (symbol.end_line - symbol.start_line) < (best.end_line - best.start_line)
        ):
            best = symbol
    return best


def format_mapped_frame(mapped: MappedFrame) -> str:
    loc = mapped.frame.path
    if mapped.frame.line is not None:
        loc = f"{mapped.rel_path or mapped.frame.path}:{mapped.frame.line}"
    elif mapped.rel_path:
        loc = mapped.rel_path
    if mapped.symbol is None:
        return f"{loc} [{mapped.status}]"
    symbol = mapped.symbol
    return (
        f"{loc} -> {symbol.rel_path}:{symbol.start_line}-{symbol.end_line} "
        f"{symbol.qualified_name} ({symbol.kind}) [{mapped.status}]"
    )
