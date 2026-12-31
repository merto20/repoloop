"""Heading-aware Markdown chunking and compact API signature chunks."""

from __future__ import annotations

import re

from docindex.models import Chunk
from repoloop_core.tokens import estimate_tokens

HEADING_RE = re.compile(r"^(#{1,3})\s+(.*\S)\s*$")
TARGET_MIN_TOKENS = 200
TARGET_MAX_TOKENS = 450


def chunk_markdown(
    text: str,
    *,
    library_id: str,
    page_path: str,
) -> list[Chunk]:
    sections = _split_sections(text)
    merged = _merge_small_sections(sections)
    chunks: list[Chunk] = []
    for heading_path, body in merged:
        for piece in _split_large(body):
            content = piece.strip()
            if not content:
                continue
            kind = "example" if "```" in content else "guide"
            chunks.append(
                Chunk(
                    library_id=library_id,
                    page_path=page_path,
                    heading_path=heading_path,
                    symbol="",
                    kind=kind,
                    content=content,
                    token_count=estimate_tokens(content),
                )
            )
    return chunks


def chunk_api(
    *,
    library_id: str,
    page_path: str,
    symbol: str,
    signature: str,
    docstring: str,
) -> Chunk:
    parts = [signature.strip()]
    if docstring.strip():
        parts.append(docstring.strip())
    content = "\n\n".join(parts)
    return Chunk(
        library_id=library_id,
        page_path=page_path,
        heading_path=symbol,
        symbol=symbol,
        kind="api",
        content=content,
        token_count=estimate_tokens(content),
    )


def _split_sections(text: str) -> list[tuple[str, str]]:
    heading_stack: list[tuple[int, str]] = []
    current_heading = ""
    current_lines: list[str] = []
    sections: list[tuple[str, str]] = []

    def flush() -> None:
        body = "\n".join(current_lines).strip()
        if body:
            sections.append((current_heading, body))

    for line in text.splitlines():
        match = HEADING_RE.match(line)
        if match:
            flush()
            level = len(match.group(1))
            title = match.group(2).strip()
            heading_stack = [item for item in heading_stack if item[0] < level]
            heading_stack.append((level, title))
            current_heading = " > ".join(item[1] for item in heading_stack)
            current_lines = [line]
            continue
        current_lines.append(line)
    flush()
    if not sections and text.strip():
        return [("", text.strip())]
    return sections


def _merge_small_sections(sections: list[tuple[str, str]]) -> list[tuple[str, str]]:
    merged: list[tuple[str, str]] = []
    for heading, body in sections:
        if (
            merged
            and estimate_tokens(merged[-1][1]) < TARGET_MIN_TOKENS
            and estimate_tokens(merged[-1][1] + "\n\n" + body) <= TARGET_MAX_TOKENS
        ):
            prev_heading, prev_body = merged[-1]
            merged[-1] = (prev_heading or heading, f"{prev_body}\n\n{body}")
            continue
        merged.append((heading, body))
    return merged


def _split_large(body: str) -> list[str]:
    if estimate_tokens(body) <= TARGET_MAX_TOKENS:
        return [body]
    pieces: list[str] = []
    current: list[str] = []
    for para in re.split(r"\n\s*\n", body):
        candidate = "\n\n".join([*current, para]).strip()
        if current and estimate_tokens(candidate) > TARGET_MAX_TOKENS:
            pieces.append("\n\n".join(current).strip())
            current = [para]
            continue
        current.append(para)
    if current:
        pieces.append("\n\n".join(current).strip())
    return pieces or [body]
