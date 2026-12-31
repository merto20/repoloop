"""Offline extraction of TypeScript declarations and READMEs from node_modules."""

from __future__ import annotations

from pathlib import Path

from docindex.chunker import chunk_api, chunk_markdown
from docindex.models import Chunk, Dependency

_MAX_FILES = 200
_MAX_FILE_BYTES = 400_000


def extract_node_dependency(repo: Path, dep: Dependency) -> list[Chunk]:
    root = repo / "node_modules" / dep.name
    if not root.is_dir():
        return []
    chunks: list[Chunk] = []
    readme = _find_readme(root)
    if readme is not None:
        chunks.extend(
            chunk_markdown(
                readme.read_text(encoding="utf-8", errors="replace"),
                library_id=dep.library_id,
                page_path=readme.name,
            )
        )
    files = [
        path
        for path in sorted(root.rglob("*.d.ts"))
        if path.is_file() and path.stat().st_size <= _MAX_FILE_BYTES
    ][:_MAX_FILES]
    for path in files:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        chunks.extend(_chunks_from_dts(text, library_id=dep.library_id, page_path=rel))
    return chunks


def _chunks_from_dts(text: str, *, library_id: str, page_path: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    pending_doc = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("/**") or line.startswith("*") or line.startswith("*/"):
            pending_doc = f"{pending_doc} {line.strip('/* ')}".strip()
            continue
        symbol = _dts_symbol(line)
        if symbol:
            chunks.append(
                chunk_api(
                    library_id=library_id,
                    page_path=page_path,
                    symbol=symbol,
                    signature=line.rstrip("{; "),
                    docstring=pending_doc,
                )
            )
        pending_doc = ""
    return chunks


def _dts_symbol(line: str) -> str | None:
    for prefix in (
        "export declare function ",
        "export function ",
        "export declare class ",
        "export class ",
        "export declare const ",
        "export const ",
        "export interface ",
        "export type ",
        "declare function ",
        "declare class ",
    ):
        if line.startswith(prefix):
            rest = line[len(prefix) :]
            name = rest.split("(")[0].split("<")[0].split(":")[0].split("=")[0].strip()
            return name or None
    return None


def _find_readme(root: Path) -> Path | None:
    for name in ("README.md", "README"):
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None
