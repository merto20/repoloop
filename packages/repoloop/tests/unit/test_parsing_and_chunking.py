"""Unit tests for Tree-sitter extraction and AST/fallback chunking across languages."""

from __future__ import annotations

from pathlib import Path

from repoloop.config import ChunkingConfig
from repoloop.parsing.chunker import chunk_file
from repoloop.parsing.extractor import extract_file

FIXTURE_REPO = Path(__file__).resolve().parents[1] / "fixtures" / "sample_repo"


def _known_paths() -> set[str]:
    return {p.relative_to(FIXTURE_REPO).as_posix() for p in FIXTURE_REPO.rglob("*") if p.is_file()}


def test_python_extraction_symbols_docstrings_and_internal_imports() -> None:
    rel = "src/auth/service.py"
    src = (FIXTURE_REPO / rel).read_text(encoding="utf-8")
    ext = extract_file(rel, src, known_paths=_known_paths())

    assert ext.language == "python"
    by_qname = {s.qualified_name: s for s in ext.symbols}
    assert set(by_qname) == {
        "AuthService",
        "AuthService.authenticate",
        "AuthService.revoke",
        "create_default_service",
    }
    assert by_qname["AuthService"].kind == "class"
    assert by_qname["AuthService.authenticate"].kind == "method"
    assert by_qname["AuthService.authenticate"].parent_symbol == "AuthService"
    assert "bearer token" in (by_qname["AuthService.authenticate"].docstring or "")

    import_edges = [e for e in ext.edges if e.kind == "imports"]
    assert any(e.to_path == "src/auth/tokens.py" for e in import_edges)
    call_edges = [e for e in ext.edges if e.kind == "calls"]
    assert any(
        e.to_target == "verify_token" and e.from_symbol == "AuthService.authenticate"
        for e in call_edges
    )


def test_typescript_extraction() -> None:
    rel = "web/client.ts"
    src = (FIXTURE_REPO / rel).read_text(encoding="utf-8")
    ext = extract_file(rel, src, known_paths=_known_paths())

    assert ext.language == "typescript"
    qnames = {s.qualified_name for s in ext.symbols}
    assert {"UserProfile", "UserClient", "UserClient.fetchUser", "buildClient"}.issubset(qnames)
    assert any(e.kind == "imports" and e.to_path == "web/utils.ts" for e in ext.edges)


def test_go_extraction() -> None:
    rel = "go/worker.go"
    src = (FIXTURE_REPO / rel).read_text(encoding="utf-8")
    ext = extract_file(rel, src, known_paths=_known_paths())

    assert ext.language == "go"
    by_qname = {s.qualified_name: s for s in ext.symbols}
    assert "Runner" in by_qname
    assert "JobWorker" in by_qname
    assert "JobWorker.Run" in by_qname
    assert "NewWorker" in by_qname
    assert any(e.kind == "imports" and e.to_target == "fmt" for e in ext.edges)


def test_rust_extraction() -> None:
    rel = "rust/engine.rs"
    src = (FIXTURE_REPO / rel).read_text(encoding="utf-8")
    ext = extract_file(rel, src, known_paths=_known_paths())

    assert ext.language == "rust"
    by_qname = {s.qualified_name: s for s in ext.symbols}
    assert {"Engine", "Runnable", "Engine.launch", "Engine.report", "default_engine"}.issubset(
        set(by_qname)
    )
    assert by_qname["Engine.launch"].kind == "method"
    assert by_qname["Engine.launch"].parent_symbol == "Engine"


def test_java_extraction() -> None:
    rel = "java/InvoiceCalculator.java"
    src = (FIXTURE_REPO / rel).read_text(encoding="utf-8")
    ext = extract_file(rel, src, known_paths=_known_paths())

    assert ext.language == "java"
    qnames = {s.qualified_name for s in ext.symbols}
    assert {"InvoiceCalculator", "InvoiceCalculator.sum"}.issubset(qnames)


def test_chunker_headers_overlap_and_tier2_fallback() -> None:
    rel = "src/auth/service.py"
    src = (FIXTURE_REPO / rel).read_text(encoding="utf-8")
    ext = extract_file(rel, src)
    chunks = chunk_file(rel, src, ext.symbols)
    assert chunks
    assert all(ch.text.startswith(f"# File: {rel} | Symbol: ") for ch in chunks)
    assert any("AuthService.authenticate" in ch.text for ch in chunks)

    # Oversized function splits with overlap
    big_fn = "def big():\n" + "\n".join(f"    x_{i} = {i} * 123456789" for i in range(120))
    big_ext = extract_file("big.py", big_fn)
    split_chunks = chunk_file(
        "big.py",
        big_fn,
        big_ext.symbols,
        config=ChunkingConfig(max_chunk_tokens=100, overlap_lines=10),
    )
    assert len(split_chunks) >= 3
    assert split_chunks[1].start_line < split_chunks[0].end_line

    # Markdown heading fallback
    md = (FIXTURE_REPO / "docs/guide.md").read_text(encoding="utf-8")
    md_chunks = chunk_file("docs/guide.md", md, [])
    assert {c.symbol_name for c in md_chunks} >= {
        "Architecture Guide",
        "Authentication Flow",
        "Worker Pipeline",
    }

    # YAML block fallback
    yml = (FIXTURE_REPO / "config/deploy.yaml").read_text(encoding="utf-8")
    yml_chunks = chunk_file("config/deploy.yaml", yml, [])
    assert {c.symbol_name for c in yml_chunks} >= {"service", "database"}
