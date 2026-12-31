"""Bounded URL fetch with a simple HTML-to-text fallback."""

from __future__ import annotations

from html.parser import HTMLParser

import httpx

from docindex.chunker import chunk_markdown
from docindex.models import Chunk

_MAX_BYTES = 1_000_000


def fetch_web_docs(url: str, *, library_id: str, timeout: float = 20.0) -> list[Chunk]:
    response = httpx.get(url, timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    content_type = response.headers.get("content-type", "")
    text = response.text[:_MAX_BYTES]
    if "html" in content_type or text.lstrip().startswith("<"):
        text = _html_to_text(text)
    page_path = url.rsplit("/", 1)[-1] or "index"
    return chunk_markdown(text, library_id=library_id, page_path=page_path)


def _html_to_text(html: str) -> str:
    parser = _HTMLTextExtractor()
    parser.feed(html)
    return parser.text()


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._chunks: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._skip += 1
        if tag in {"p", "div", "br", "li", "h1", "h2", "h3", "tr"}:
            self._chunks.append("\n")
        if tag in {"h1", "h2", "h3"}:
            level = {"h1": "#", "h2": "##", "h3": "###"}[tag]
            self._chunks.append(f"{level} ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self._skip:
            self._skip -= 1
        if tag in {"p", "div", "li", "h1", "h2", "h3"}:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        text = " ".join(data.split())
        if text:
            self._chunks.append(text + " ")

    def text(self) -> str:
        return "".join(self._chunks).strip()
