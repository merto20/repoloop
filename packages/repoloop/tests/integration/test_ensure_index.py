"""Integration tests for `repoloop ensure` and MCP startup index refresh."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from repoloop.cli import app
from repoloop.config import CacheConfig, EmbeddingsConfig, MCPConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.ensure import ensure_index
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import connect_lancedb
from repoloop.storage.query import QueryEngine
from repoloop.storage.schemas import get_latest_meta
from repoloop.storage.staleness import check_staleness

FIXTURE_REPO = Path(__file__).resolve().parents[1] / "fixtures" / "sample_repo"


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


def _cfg(tmp_path: Path) -> RepoLoopConfig:
    return RepoLoopConfig(
        repo_id="ensure-repo",
        embeddings=EmbeddingsConfig(provider="hash", model="hash-v1", dims=64),
        cache=CacheConfig(dir=tmp_path / "cache", max_snapshots=3),
        mcp=MCPConfig(default_max_tokens=800, hard_max_tokens=2000),
        local_db_path=tmp_path / "ensure.lance",
    )


@pytest.mark.integration
def test_ensure_full_incremental_current_and_dirty(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    cfg = _cfg(tmp_path)
    embedder = HashEmbedder(dims=64)

    missing = ensure_index(repo, cfg, embedder=embedder)
    assert missing.action == "built_full"
    assert missing.build is not None
    db = connect_lancedb(missing.db_uri)
    meta = get_latest_meta(db)
    assert meta is not None
    assert check_staleness(repo, meta).state == "synced"

    current = ensure_index(repo, cfg, embedder=embedder)
    assert current.action == "current"

    tokens = repo / "src" / "auth" / "tokens.py"
    tokens.write_text(
        tokens.read_text(encoding="utf-8") + "\n# dirty ensure skip\n", encoding="utf-8"
    )
    dirty = ensure_index(repo, cfg, embedder=embedder)
    assert dirty.action == "dirty"
    assert dirty.staleness is not None
    assert dirty.staleness.state == "dirty"
    meta_after_dirty = get_latest_meta(connect_lancedb(dirty.db_uri))
    assert meta_after_dirty is not None
    assert meta_after_dirty.snapshot_id == meta.snapshot_id

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "advance HEAD")
    stale = ensure_index(repo, cfg, embedder=embedder)
    assert stale.action == "built_incremental"
    assert stale.build is not None
    refreshed = get_latest_meta(connect_lancedb(stale.db_uri))
    assert refreshed is not None
    assert check_staleness(repo, refreshed).state == "synced"


@pytest.mark.integration
def test_ensure_then_search_finds_committed_symbol(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    cfg = _cfg(tmp_path)
    embedder = HashEmbedder(dims=64)
    ensure_index(repo, cfg, embedder=embedder)

    new_file = repo / "src" / "auth" / "refresh.py"
    new_file.write_text(
        "def rotate_refresh_token(token: str) -> str:\n"
        '    """Issue a replacement refresh token."""\n'
        '    return f"refresh:{token}"\n',
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add refresh token helper")

    result = ensure_index(repo, cfg, embedder=embedder)
    assert result.action == "built_incremental"

    engine = QueryEngine(connect_lancedb(result.db_uri), embedder=embedder)
    hits = engine.search_code("rotate_refresh_token", limit=5)
    assert any(hit.rel_path == "src/auth/refresh.py" for hit in hits.hits)

    toolbox = RepoLoopToolbox(
        repo,
        cfg,
        db_uri=result.db_uri,
        embedder=embedder,
        startup_sync=False,
    )
    found = toolbox.search_code("rotate_refresh_token", limit=5, max_tokens=800)
    assert "src/auth/refresh.py" in found
    status = toolbox.index_status(max_tokens=800)
    assert "synced" in status.lower() or "Status (synced)" in status


@pytest.mark.integration
def test_ensure_dirty_tree_keeps_live_symbol_source(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    cfg = _cfg(tmp_path)
    embedder = HashEmbedder(dims=64)
    built = ensure_index(repo, cfg, embedder=embedder)

    service = repo / "src" / "auth" / "service.py"
    service.write_text(
        service.read_text(encoding="utf-8").replace(
            "return verify_token(token)",
            "return verify_token(token) and True  # dirty live read",
        ),
        encoding="utf-8",
    )
    skipped = ensure_index(repo, cfg, embedder=embedder)
    assert skipped.action == "dirty"

    toolbox = RepoLoopToolbox(
        repo,
        cfg,
        db_uri=built.db_uri,
        embedder=embedder,
        startup_sync=False,
    )
    source = toolbox.get_symbol_source(
        "authenticate", rel_path="src/auth/service.py", max_tokens=800
    )
    assert "dirty live read" in source
    status = toolbox.index_status(max_tokens=800)
    assert "dirty" in status.lower()


@pytest.mark.integration
def test_ensure_cli_builds_and_reports_current(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / ".repoloop.toml").write_text(
        'repo_id = "ensure-cli"\n'
        f'local_db_path = "{(tmp_path / "cli.lance").as_posix()}"\n'
        "[embeddings]\n"
        'provider = "hash"\n'
        'model = "hash-v1"\n'
        "dims = 64\n"
        "[cache]\n"
        f'dir = "{(tmp_path / "cli-cache").as_posix()}"\n',
        encoding="utf-8",
    )
    _git(repo, "add", ".repoloop.toml")
    _git(repo, "commit", "-m", "add repoloop config")
    runner = CliRunner()
    first = runner.invoke(app, ["ensure", "--repo", str(repo)])
    assert first.exit_code == 0, first.output
    assert "Built (full)" in first.output

    second = runner.invoke(app, ["ensure", "--repo", str(repo)])
    assert second.exit_code == 0, second.output
    assert "already current" in second.output
