"""Load the exact indexed source of one symbol without storing whole files in the index."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from repoloop.config import DiscoveryConfig
from repoloop.discovery import is_excluded_path
from repoloop.git_utils import read_git_blob
from repoloop.storage.query import IndexedFile, QueryEngine, SymbolHit


@dataclass(frozen=True)
class SymbolSource:
    """Source lines for a symbol, starting at `start_line`. `None` marks an unavailable line."""

    symbol: SymbolHit
    start_line: int
    lines: list[str | None]
    local_differs: bool = False
    from_worktree: bool = False

    @property
    def complete(self) -> bool:
        return all(line is not None for line in self.lines)


def _read_working_copy(repo_root: Path, indexed: IndexedFile) -> bytes | None:
    root = repo_root.resolve()
    path = root / indexed.rel_path
    try:
        # Resolving must be a no-op, which rejects symlinks anywhere in the path.
        if path.resolve() != path or not path.is_file():
            return None
        if path.stat().st_size != indexed.size_bytes:
            return None
        with path.open("rb") as fh:
            return fh.read(indexed.size_bytes + 1)
    except (OSError, RuntimeError):
        return None


def _matches(data: bytes | None, indexed: IndexedFile) -> bool:
    return data is not None and hashlib.sha256(data).hexdigest() == indexed.sha256


def _split_lines(data: bytes, symbol: SymbolHit) -> list[str]:
    # Mirror Path.read_text(errors="replace") used by the builder.
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    if symbol.kind in {"section", "block"}:
        return text.splitlines()  # Chunk-derived ranges use the chunker's splitting.
    return text.split("\n")  # Tree-sitter rows advance only on newlines.


def load_symbol_source(
    engine: QueryEngine,
    symbol: SymbolHit,
    repo_root: Path,
    config: DiscoveryConfig,
    *,
    start_line: int | None = None,
    context_lines: int = 0,
) -> SymbolSource | None:
    """Return the indexed version of a symbol's source, or None if the file is excluded.

    Local or committed content is used only when it matches the indexed hash.
    Otherwise the source is rebuilt from indexed chunks, which may have gaps.
    """
    if is_excluded_path(symbol.rel_path, config):
        return None
    indexed = engine.get_indexed_file(symbol.rel_path)
    if indexed is None:
        return None

    safe_ctx = max(0, min(context_lines, 20))
    start = max(1, symbol.start_line - safe_ctx) if start_line is None else start_line
    end = symbol.end_line + safe_ctx
    data: bytes | None = None
    local_differs = False
    if 0 <= indexed.size_bytes <= config.max_file_bytes:
        data = _read_working_copy(repo_root, indexed)
        local_differs = not _matches(data, indexed)
        if local_differs:
            data = read_git_blob(
                repo_root, engine.meta.commit_sha, symbol.rel_path, indexed.size_bytes
            )
            if not _matches(data, indexed):
                data = None

    if data is not None:
        file_lines = _split_lines(data, symbol)
        last_line = len(file_lines) - 1 if file_lines and file_lines[-1] == "" else len(file_lines)
        if symbol.end_line <= len(file_lines):
            clamped_end = min(max(symbol.end_line, last_line), end)
            return SymbolSource(
                symbol, start, list(file_lines[start - 1 : clamped_end]), local_differs
            )

    stored = engine.get_chunk_lines(symbol.rel_path, start, symbol.end_line)
    return SymbolSource(
        symbol, start, [stored.get(n) for n in range(start, symbol.end_line + 1)], local_differs
    )
