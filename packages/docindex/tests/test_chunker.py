from docindex.chunker import chunk_api, chunk_markdown
from repoloop_core.tokens import estimate_tokens


def test_chunk_markdown_keeps_headings_and_code() -> None:
    text = """
# Hybrid search

LanceDB combines BM25 and vectors.

```python
table.search(query)
```

## Rerank

RRF merges the two ranked lists.
"""
    chunks = chunk_markdown(text, library_id="pypi:lancedb@0.20.1", page_path="docs/search.md")
    assert chunks
    assert any("Hybrid search" in chunk.heading_path for chunk in chunks)
    assert any(chunk.kind == "example" for chunk in chunks)
    assert all(chunk.token_count == estimate_tokens(chunk.content) for chunk in chunks)


def test_chunk_api_includes_signature_and_docstring() -> None:
    chunk = chunk_api(
        library_id="pypi:demo@1.0.0",
        page_path="demo/__init__.py",
        symbol="demo.search",
        signature="def search(query: str, limit: int = 10) -> list[str]",
        docstring="Return matching rows.",
    )
    assert chunk.kind == "api"
    assert "def search" in chunk.content
    assert "Return matching rows." in chunk.content
