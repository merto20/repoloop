"""Integration tests for incremental build, vector reuse, version pinning, hybrid queries, rollback, and purge."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from repoloop.config import EmbeddingsConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.storage.builder import build_index, connect_lancedb
from repoloop.storage.maintenance import (
    purge_paths_from_history,
    rollback_to_snapshot,
    verify_database,
)
from repoloop.storage.query import QueryEngine
from repoloop.storage.schemas import CHUNKS_TABLE, chunks_schema, get_latest_meta, records_to_arrow
from repoloop.storage.staleness import check_staleness

FIXTURE_REPO = Path(__file__).resolve().parents[1] / "fixtures" / "sample_repo"


class CountingHashEmbedder(HashEmbedder):
    """HashEmbedder subclass that tracks how many chunks were actually embedded."""

    def __init__(self, dims: int = 64) -> None:
        super().__init__(dims=dims, model_id="counting-hash-v1")
        self.batch_texts_embedded: int = 0

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        self.batch_texts_embedded += len(texts)
        return super().embed_batch(texts)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def _init_sample_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    return repo


@pytest.mark.integration
def test_full_then_incremental_edit_rename_delete_reuses_vectors(tmp_path: Path) -> None:
    repo = _init_sample_git_repo(tmp_path)
    db_path = tmp_path / "index.lance"
    embedder = CountingHashEmbedder(dims=64)
    cfg = RepoLoopConfig(
        repo_id="sample-repo",
        embeddings=EmbeddingsConfig(provider="hash", model="counting-hash-v1", dims=64),
    )

    rep1 = build_index(repo, cfg, db_uri=db_path, embedder=embedder)
    assert rep1.mode == "full"
    assert rep1.files_total == 9
    assert embedder.batch_texts_embedded > 0

    # 1. Rename web/utils.ts -> web/helpers.ts (identical content -> should reuse vector!)
    # 2. Delete java/InvoiceCalculator.java
    # 3. Modify src/auth/service.py by adding a new function (existing methods keep identical body -> reused!)
    embedder.batch_texts_embedded = 0
    _git(repo, "mv", "web/utils.ts", "web/helpers.ts")
    _git(repo, "rm", "java/InvoiceCalculator.java")
    svc = repo / "src/auth/service.py"
    svc.write_text(
        svc.read_text(encoding="utf-8")
        + "\n\ndef audit_login(user: str) -> str:\n    return f'login:{user}'\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "rename, delete, edit")

    rep2 = build_index(repo, cfg, db_uri=db_path, embedder=embedder)
    assert rep2.mode == "incremental"
    assert rep2.files_deleted == 2  # web/utils.ts + java/InvoiceCalculator.java
    assert rep2.files_added == 1  # web/helpers.ts
    assert rep2.files_modified == 1  # src/auth/service.py
    assert rep2.embeddings_reused >= 3  # renamed file + unchanged AuthService methods reused
    assert rep2.embeddings_computed == 1  # ONLY the genuinely new audit_login chunk!
    assert embedder.batch_texts_embedded == 1

    db = connect_lancedb(db_path)
    engine = QueryEngine(db, embedder=embedder)

    # Deleted file & symbol must be completely gone
    assert engine.find_symbol("InvoiceCalculator") == []
    assert engine.get_file_outline("java/InvoiceCalculator.java") == []

    # New symbol must be present
    assert any(s.name == "audit_login" for s in engine.find_symbol("audit_login"))
    assert verify_database(db).ok


@pytest.mark.integration
def test_cross_table_version_pinning_hides_uncommitted_writes(tmp_path: Path) -> None:
    repo = _init_sample_git_repo(tmp_path)
    db_path = tmp_path / "pinned.lance"
    embedder = HashEmbedder(dims=64)
    cfg = RepoLoopConfig(
        repo_id="sample-repo",
        embeddings=EmbeddingsConfig(provider="hash", model="hash-v1", dims=64),
    )

    rep = build_index(repo, cfg, db_uri=db_path, embedder=embedder)
    db = connect_lancedb(db_path)

    # Simulate an interrupted CI write: append an uncommitted row directly to `chunks`
    # WITHOUT updating `meta`.
    chunks_tbl = db.open_table(CHUNKS_TABLE)
    before_ver = chunks_tbl.version
    assert before_ver == rep.meta.chunks_table_version

    fake_row = {
        "chunk_id": "uncommitted-chunk-999",
        "rel_path": "src/uncommitted_secret.py",
        "language": "python",
        "symbol_name": "uncommitted_fn",
        "kind": "function",
        "start_line": 1,
        "end_line": 2,
        "content_hash": "deadbeef" * 8,
        "text": "# File: src/uncommitted_secret.py | Symbol: uncommitted_fn (function) | Lines: 1-2\ndef uncommitted_fn(): pass",
        "vector": [0.1] * 64,
    }
    chunks_tbl.add(records_to_arrow([fake_row], chunks_schema(64)))
    assert chunks_tbl.version > before_ver

    # A reader using QueryEngine pins to latest meta (v1) and MUST NOT see the half-written row!
    engine = QueryEngine(db, embedder=embedder)
    all_rows = engine._tables[CHUNKS_TABLE].to_arrow().to_pylist()
    assert all(r["chunk_id"] != "uncommitted-chunk-999" for r in all_rows)


@pytest.mark.integration
def test_hybrid_search_fts_fallback_dependencies_and_staleness(tmp_path: Path) -> None:
    repo = _init_sample_git_repo(tmp_path)
    db_path = tmp_path / "query.lance"
    embedder = HashEmbedder(dims=64)
    cfg = RepoLoopConfig(
        repo_id="sample-repo",
        embeddings=EmbeddingsConfig(provider="hash", model="hash-v1", dims=64),
    )

    build_index(repo, cfg, db_uri=db_path, embedder=embedder)
    db = connect_lancedb(db_path)

    # Hybrid search with path_prefix + language filter
    engine = QueryEngine(db, embedder=embedder)
    res = engine.search_code(
        "verify bearer token authentication",
        path_prefix="src/auth/",
        language="python",
        limit=5,
    )
    assert res.search_mode == "hybrid"
    assert res.hits
    assert all(h.rel_path.startswith("src/auth/") for h in res.hits)

    # Graceful offline FTS-only fallback when embedder is None
    fts_engine = QueryEngine(db, embedder=None)
    fts_res = fts_engine.search_code("authenticate token")
    assert fts_res.search_mode == "fts_only"
    assert fts_res.notice is not None
    assert any(h.rel_path == "src/auth/service.py" for h in fts_res.hits)

    # File outline & dependencies
    outline = engine.get_file_outline("src/auth/service.py")
    assert [s.qualified_name for s in outline] == [
        "AuthService",
        "AuthService.authenticate",
        "AuthService.revoke",
        "create_default_service",
    ]
    deps = engine.get_dependencies("src/auth/service.py", direction="upstream", depth=1)
    assert any(e.to_path == "src/auth/tokens.py" for e in deps.upstream)
    down = engine.get_dependencies("src/auth/tokens.py", direction="downstream", depth=1)
    assert any(e.from_path == "src/auth/service.py" for e in down.downstream)

    # Staleness: synced -> dirty -> stale
    meta = get_latest_meta(db)
    assert meta is not None
    assert check_staleness(repo, meta).state == "synced"

    (repo / "src/auth/tokens.py").write_text("# dirty edit\n", encoding="utf-8")
    dirty_report = check_staleness(repo, meta)
    assert dirty_report.state == "dirty"
    assert dirty_report.flag_dirty(["src/auth/tokens.py", "go/worker.go"]) == ["src/auth/tokens.py"]

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "advance HEAD")
    stale_report = check_staleness(repo, meta)
    assert stale_report.state == "stale"
    assert stale_report.commits_ahead == 1


@pytest.mark.integration
def test_rollback_and_secret_purge_from_history(tmp_path: Path) -> None:
    repo = _init_sample_git_repo(tmp_path)
    db_path = tmp_path / "maint.lance"
    embedder = HashEmbedder(dims=64)
    cfg = RepoLoopConfig(
        repo_id="sample-repo",
        embeddings=EmbeddingsConfig(provider="hash", model="hash-v1", dims=64),
    )

    rep1 = build_index(repo, cfg, db_uri=db_path, embedder=embedder, optimize=False)

    # Commit a sensitive file that slipped past custom config and index it in v2
    (repo / "src/auth/leaked_config.py").write_text(
        "TOKEN = 'top-secret-token-xyz'\n", encoding="utf-8"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add leaked file")
    rep2 = build_index(repo, cfg, db_uri=db_path, embedder=embedder, optimize=False)
    assert rep2.meta.commit_sha != rep1.meta.commit_sha

    db = connect_lancedb(db_path)
    engine2 = QueryEngine(db, embedder=embedder)
    assert any(
        h.rel_path == "src/auth/leaked_config.py"
        for h in engine2.search_code("top-secret-token-xyz").hits
    )

    # Rollback to snapshot 1 -> leaked_config.py disappears
    rolled = rollback_to_snapshot(db, snapshot_id=rep1.meta.snapshot_id)
    assert rolled.commit_sha == rep1.meta.commit_sha
    engine_rb = QueryEngine(db, embedder=embedder)
    assert all(
        h.rel_path != "src/auth/leaked_config.py"
        for h in engine_rb.search_code("top-secret-token-xyz").hits
    )

    # Now rebuild with leaked file and run full history purge
    build_index(repo, cfg, db_uri=db_path, embedder=embedder, optimize=False)
    purge_paths_from_history(db, ["src/auth/leaked_config.py"])
    engine_purged = QueryEngine(db, embedder=embedder)
    assert all(
        r["rel_path"] != "src/auth/leaked_config.py"
        for r in engine_purged._tables[CHUNKS_TABLE].to_arrow().to_pylist()
    )
    # Old versions referencing the leaked file must be pruned and no longer checkout-able
    chunks_tbl = db.open_table(CHUNKS_TABLE)
    versions = [v["version"] for v in chunks_tbl.list_versions()]
    assert rep2.meta.chunks_table_version not in versions
