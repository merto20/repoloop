"""AST-aware code chunker with structured Tier 2 fallback (Markdown, YAML, TOML, JSON, HCL, SQL)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from repoloop.config import ChunkingConfig
from repoloop.parsing.extractor import ExtractedSymbol
from repoloop.parsing.registry import LanguageSpec, detect_language


@dataclass(frozen=True)
class CodeChunk:
    """Single searchable chunk ready for embedding and LanceDB `chunks` storage."""

    chunk_id: str
    rel_path: str
    language: str
    symbol_name: str | None
    kind: str
    start_line: int
    end_line: int
    content_hash: str
    text: str

    def to_record(self, vector: list[float]) -> dict[str, object]:
        return {
            "chunk_id": self.chunk_id,
            "rel_path": self.rel_path,
            "language": self.language,
            "symbol_name": self.symbol_name,
            "kind": self.kind,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "content_hash": self.content_hash,
            "text": self.text,
            "vector": vector,
        }


def estimate_tokens(text: str) -> int:
    """Fast heuristic token estimator (~4 chars per token for source code)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _format_header(
    rel_path: str,
    symbol_name: str | None,
    kind: str,
    start_line: int,
    end_line: int,
) -> str:
    sym_label = symbol_name or "<module>"
    return f"# File: {rel_path} | Symbol: {sym_label} ({kind}) | Lines: {start_line}-{end_line}"


def _make_chunk(
    *,
    rel_path: str,
    language: str,
    symbol_name: str | None,
    kind: str,
    start_line: int,
    end_line: int,
    body: str,
) -> CodeChunk:
    header = _format_header(rel_path, symbol_name, kind, start_line, end_line)
    full_text = f"{header}\n{body.rstrip()}"
    normalized_body = "\n".join(line.rstrip() for line in body.splitlines()).strip()
    content_hash = hashlib.sha256(normalized_body.encode("utf-8")).hexdigest()
    chunk_id = hashlib.sha256(
        f"{rel_path}:{start_line}:{end_line}:{content_hash}".encode()
    ).hexdigest()[:24]
    return CodeChunk(
        chunk_id=chunk_id,
        rel_path=rel_path,
        language=language,
        symbol_name=symbol_name,
        kind=kind,
        start_line=start_line,
        end_line=end_line,
        content_hash=content_hash,
        text=full_text,
    )


def _split_lines_with_overlap(
    lines: list[str],
    base_start_line: int,
    *,
    rel_path: str,
    language: str,
    symbol_name: str | None,
    kind: str,
    max_tokens: int,
    overlap_lines: int,
) -> list[CodeChunk]:
    """Split a contiguous line block into token-bounded chunks with line overlap."""
    if not lines:
        return []

    full_body = "\n".join(lines)
    if estimate_tokens(full_body) <= max_tokens:
        return [
            _make_chunk(
                rel_path=rel_path,
                language=language,
                symbol_name=symbol_name,
                kind=kind,
                start_line=base_start_line,
                end_line=base_start_line + len(lines) - 1,
                body=full_body,
            )
        ]

    chunks: list[CodeChunk] = []
    max_chars = max(200, max_tokens * 4)
    start_idx = 0
    total = len(lines)

    while start_idx < total:
        char_count = 0
        end_idx = start_idx
        while end_idx < total:
            line_len = len(lines[end_idx]) + 1
            if end_idx > start_idx and char_count + line_len > max_chars:
                break
            char_count += line_len
            end_idx += 1

        segment = "\n".join(lines[start_idx:end_idx])
        chunks.append(
            _make_chunk(
                rel_path=rel_path,
                language=language,
                symbol_name=symbol_name,
                kind=kind,
                start_line=base_start_line + start_idx,
                end_line=base_start_line + end_idx - 1,
                body=segment,
            )
        )

        if end_idx >= total:
            break
        step = max(1, (end_idx - start_idx) - overlap_lines)
        start_idx += step

    return chunks


def _chunk_markdown(
    rel_path: str,
    lines: list[str],
    cfg: ChunkingConfig,
) -> list[CodeChunk]:
    """Split Markdown by heading hierarchy (#, ##, ###, ...)."""
    heading_re = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
    sections: list[tuple[str | None, int, int]] = []
    cur_heading: str | None = None
    cur_start = 1

    for idx, line in enumerate(lines, start=1):
        match = heading_re.match(line)
        if match:
            if idx > cur_start:
                sections.append((cur_heading, cur_start, idx - 1))
            cur_heading = match.group(2).strip()
            cur_start = idx

    if cur_start <= len(lines):
        sections.append((cur_heading, cur_start, len(lines)))

    chunks: list[CodeChunk] = []
    for heading, s_line, e_line in sections:
        seg = lines[s_line - 1 : e_line]
        if not any(ln.strip() for ln in seg):
            continue
        chunks.extend(
            _split_lines_with_overlap(
                seg,
                s_line,
                rel_path=rel_path,
                language="markdown",
                symbol_name=heading,
                kind="section",
                max_tokens=cfg.max_chunk_tokens,
                overlap_lines=cfg.overlap_lines,
            )
        )
    return chunks


def _chunk_structured_blocks(
    rel_path: str,
    language: str,
    lines: list[str],
    cfg: ChunkingConfig,
) -> list[CodeChunk]:
    """Split YAML, TOML, JSON, Terraform/HCL, or SQL into top-level blocks."""
    boundary_patterns: dict[str, re.Pattern[str]] = {
        "toml": re.compile(r"^\[([^\]]+)\]\s*$"),
        "yaml": re.compile(r"^([A-Za-z0-9_.-]+)\s*:(?:\s|$)"),
        "terraform": re.compile(r"^(resource|data|module|variable|output|locals|provider)\b.*"),
        "sql": re.compile(
            r"^(CREATE|ALTER|DROP|SELECT|INSERT|UPDATE|DELETE|WITH)\b", re.IGNORECASE
        ),
    }
    pattern = boundary_patterns.get(language)
    if pattern is None:
        return _split_lines_with_overlap(
            lines,
            1,
            rel_path=rel_path,
            language=language,
            symbol_name=None,
            kind="file",
            max_tokens=cfg.max_chunk_tokens,
            overlap_lines=cfg.overlap_lines,
        )

    blocks: list[tuple[str | None, int, int]] = []
    cur_name: str | None = None
    cur_start = 1

    for idx, line in enumerate(lines, start=1):
        match = pattern.match(line)
        if match and idx > cur_start:
            blocks.append((cur_name, cur_start, idx - 1))
            cur_name = match.group(1).strip() if match.lastindex else line.strip()[:60]
            cur_start = idx
        elif match and idx == cur_start:
            cur_name = match.group(1).strip() if match.lastindex else line.strip()[:60]

    if cur_start <= len(lines):
        blocks.append((cur_name, cur_start, len(lines)))

    chunks: list[CodeChunk] = []
    for name, s_line, e_line in blocks:
        seg = lines[s_line - 1 : e_line]
        if not any(ln.strip() for ln in seg):
            continue
        chunks.extend(
            _split_lines_with_overlap(
                seg,
                s_line,
                rel_path=rel_path,
                language=language,
                symbol_name=name,
                kind="block",
                max_tokens=cfg.max_chunk_tokens,
                overlap_lines=cfg.overlap_lines,
            )
        )
    return chunks


def chunk_file(
    rel_path: str,
    source_text: str,
    symbols: list[ExtractedSymbol],
    *,
    config: ChunkingConfig | None = None,
    spec: LanguageSpec | None = None,
) -> list[CodeChunk]:
    """Produce AST-aware chunks for Tier 1 languages or structured fallback chunks for Tier 2."""
    cfg = config or ChunkingConfig()
    lang_spec = spec or detect_language(rel_path)
    lines = source_text.splitlines()
    if not lines or not any(ln.strip() for ln in lines):
        return []

    if lang_spec.tier == 2 or not symbols:
        if lang_spec.name == "markdown":
            return _chunk_markdown(rel_path, lines, cfg)
        if lang_spec.name in {"yaml", "toml", "json", "terraform", "sql"}:
            return _chunk_structured_blocks(rel_path, lang_spec.name, lines, cfg)
        return _split_lines_with_overlap(
            lines,
            1,
            rel_path=rel_path,
            language=lang_spec.name,
            symbol_name=None,
            kind="module",
            max_tokens=cfg.max_chunk_tokens,
            overlap_lines=cfg.overlap_lines,
        )

    # Tier 1 AST-aware chunking:
    # Prefer leaf/method symbols + top-level functions/types; if a class has methods,
    # also emit its class header/fields before the first method so class-level context isn't lost.
    chunks: list[CodeChunk] = []
    covered_lines: set[int] = set()

    children_by_parent: dict[str, list[ExtractedSymbol]] = {}
    for sym in symbols:
        if sym.parent_symbol:
            children_by_parent.setdefault(sym.parent_symbol, []).append(sym)

    for sym in symbols:
        child_syms = children_by_parent.get(sym.name, [])
        if child_syms and sym.kind in {"class", "interface"}:
            first_child_start = min(c.start_line for c in child_syms)
            header_end = max(sym.start_line, first_child_start - 1)
            seg = lines[sym.start_line - 1 : header_end]
            if any(ln.strip() for ln in seg):
                chunks.extend(
                    _split_lines_with_overlap(
                        seg,
                        sym.start_line,
                        rel_path=rel_path,
                        language=lang_spec.name,
                        symbol_name=sym.qualified_name,
                        kind=sym.kind,
                        max_tokens=cfg.max_chunk_tokens,
                        overlap_lines=cfg.overlap_lines,
                    )
                )
                covered_lines.update(range(sym.start_line, header_end + 1))
            continue

        seg = lines[sym.start_line - 1 : sym.end_line]
        if not any(ln.strip() for ln in seg):
            continue
        chunks.extend(
            _split_lines_with_overlap(
                seg,
                sym.start_line,
                rel_path=rel_path,
                language=lang_spec.name,
                symbol_name=sym.qualified_name,
                kind=sym.kind,
                max_tokens=cfg.max_chunk_tokens,
                overlap_lines=cfg.overlap_lines,
            )
        )
        covered_lines.update(range(sym.start_line, sym.end_line + 1))

    # Capture non-trivial module-level lines not inside any symbol (e.g. imports, constants)
    uncovered_ranges: list[tuple[int, int]] = []
    run_start: int | None = None
    for lineno in range(1, len(lines) + 1):
        if lineno not in covered_lines:
            if run_start is None:
                run_start = lineno
        elif run_start is not None:
            uncovered_ranges.append((run_start, lineno - 1))
            run_start = None
    if run_start is not None:
        uncovered_ranges.append((run_start, len(lines)))

    for s_line, e_line in uncovered_ranges:
        seg = lines[s_line - 1 : e_line]
        non_empty = [ln for ln in seg if ln.strip()]
        if len(non_empty) >= 2:
            chunks.extend(
                _split_lines_with_overlap(
                    seg,
                    s_line,
                    rel_path=rel_path,
                    language=lang_spec.name,
                    symbol_name=None,
                    kind="module",
                    max_tokens=cfg.max_chunk_tokens,
                    overlap_lines=cfg.overlap_lines,
                )
            )

    chunks.sort(key=lambda c: (c.start_line, c.end_line, c.chunk_id))
    return chunks
