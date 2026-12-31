from pathlib import Path

import pytest

from docindex.indexer import add_remote_docs
from docindex.sources.web_docs import fetch_web_docs
from docindex.store import DocStore
from docindex.toolbox import DocIndexToolbox


class _FakeResponse:
    def __init__(self, text: str, content_type: str = "text/markdown") -> None:
        self.text = text
        self.content = text.encode()
        self.headers = {"content-type": content_type}

    def raise_for_status(self) -> None:
        return None


def test_fetch_web_docs_strips_html(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_get(url: str, timeout: float, follow_redirects: bool) -> _FakeResponse:
        return _FakeResponse(
            "<html><body><h1>Auth</h1><p>Use tokens.</p></body></html>", "text/html"
        )

    monkeypatch.setattr("docindex.sources.web_docs.httpx.get", fake_get)
    chunks = fetch_web_docs("https://example.test/docs", library_id="url:example@1")
    assert chunks
    assert any("tokens" in chunk.content.lower() for chunk in chunks)


def test_add_llms_txt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCINDEX_CACHE_DIR", str(tmp_path / "cache"))

    def fake_get(url: str, timeout: float, follow_redirects: bool) -> _FakeResponse:
        return _FakeResponse("# MCP\n\nTools are listed here.\n")

    monkeypatch.setattr("docindex.sources.llms_txt.httpx.get", fake_get)
    store = DocStore(tmp_path / "cache" / "registry.sqlite")
    library = add_remote_docs(
        store,
        library_id="url:mcp@1.2",
        url="https://modelcontextprotocol.io/llms-full.txt",
    )
    assert library.source_type == "llms.txt"
    result = DocIndexToolbox(store).query_docs("url:mcp@1.2", "tools")
    assert "Tools" in result or "tools" in result.lower()
