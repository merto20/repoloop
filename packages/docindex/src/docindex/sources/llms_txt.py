"""Fetch and chunk llms.txt / llms-full.txt documentation."""

from __future__ import annotations

import httpx

from docindex.chunker import chunk_markdown
from docindex.models import Chunk

_MAX_BYTES = 1_500_000


def fetch_llms_txt(url: str, *, library_id: str, timeout: float = 20.0) -> list[Chunk]:
    response = httpx.get(url, timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    text = response.text[:_MAX_BYTES]
    page_path = url.rsplit("/", 1)[-1] or "llms.txt"
    return chunk_markdown(text, library_id=library_id, page_path=page_path)
