"""Fetch version-pinned Markdown docs from a GitHub tag archive."""

from __future__ import annotations

import io
import tarfile
from pathlib import PurePosixPath

import httpx

from docindex.chunker import chunk_markdown
from docindex.models import Chunk

_MAX_BYTES = 8_000_000
_MAX_FILES = 80


def fetch_github_docs(
    repo: str,
    tag: str,
    *,
    library_id: str,
    docs_path: str = "docs",
    timeout: float = 30.0,
) -> list[Chunk]:
    url = f"https://github.com/{repo}/archive/refs/tags/{tag}.tar.gz"
    response = httpx.get(url, timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    payload = response.content[:_MAX_BYTES]
    chunks: list[Chunk] = []
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        members = [member for member in archive.getmembers() if member.isfile()]
        selected = [member for member in members if _wanted(member.name, docs_path)]
        for member in selected[:_MAX_FILES]:
            extracted = archive.extractfile(member)
            if extracted is None:
                continue
            text = extracted.read().decode("utf-8", errors="replace")
            page_path = _page_path(member.name, docs_path)
            chunks.extend(chunk_markdown(text, library_id=library_id, page_path=page_path))
    return chunks


def _wanted(name: str, docs_path: str) -> bool:
    path = PurePosixPath(name)
    if ".." in path.parts:
        return False
    parts = path.parts[1:] if path.parts else ()
    if not parts:
        return False
    filename = parts[-1].lower()
    if filename in {"readme.md", "readme.rst"} and len(parts) == 1:
        return True
    prefix = docs_path.strip("/").split("/")
    return parts[: len(prefix)] == tuple(prefix) and filename.endswith(".md")


def _page_path(name: str, docs_path: str) -> str:
    path = PurePosixPath(name)
    parts = path.parts[1:] if path.parts else ()
    return "/".join(parts) if parts else docs_path
