"""Integration tests for the deterministic repository map."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from repoloop.config import CacheConfig, EmbeddingsConfig, MCPConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.mcp_server.budget import estimate_tokens
from repoloop.mcp_server.server import create_mcp_server
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import build_index

pytestmark = pytest.mark.integration

FIXTURE_REPO = Path(__file__).resolve().parents[1] / "fixtures" / "sample_repo"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_repo_map(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    cfg = RepoLoopConfig(
        embeddings=EmbeddingsConfig(provider="hash", dims=64),
        cache=CacheConfig(dir=tmp_path / "cache"),
        mcp=MCPConfig(default_max_tokens=800, hard_max_tokens=2000),
    )
    db = tmp_path / "map.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    tools = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)

    out = tools.get_repo_map(max_tokens=800)
    assert estimate_tokens(out) <= 800
    assert "src/" in out and "auth/" in out
    assert "tokens.py" in out and "Token validation helpers" in out
    assert "service.py" in out and "Authentication service module" in out
    assert "imports tokens.py" in out
    assert "guide.md" in out and "Architecture Guide" in out
    assert "```" not in out

    scoped = tools.get_repo_map(path_prefix="src/auth/", max_tokens=800)
    assert "tokens.py" in scoped and "service.py" in scoped
    assert "client.ts" not in scoped and "guide.md" not in scoped

    tight = tools.get_repo_map(max_tokens=80)
    assert estimate_tokens(tight) <= 80

    (repo / "src" / "auth" / "tokens.py").write_text(
        '"""Edited token helpers."""\n\ndef verify_token(token: str) -> bool:\n    return True\n',
        encoding="utf-8",
    )
    (repo / "src" / "auth" / "extra.py").write_text("VALUE = 1\n", encoding="utf-8")
    dirty = tools.get_repo_map(path_prefix="src/auth/", max_tokens=800)
    assert "tokens.py [DIRTY]" in dirty
    assert "Edited token helpers" in dirty
    assert "extra.py [DIRTY]" in dirty and "untracked" in dirty
    assert "inspect working copy" not in dirty


async def test_repo_map_mcp_registration(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    cfg = RepoLoopConfig(
        embeddings=EmbeddingsConfig(provider="hash", dims=64),
        cache=CacheConfig(dir=tmp_path / "cache"),
    )
    db = tmp_path / "map-mcp.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    server = create_mcp_server(repo, cfg, db_uri=db, startup_sync=False)
    result = await server.call_tool("get_repo_map", {"path_prefix": "src/auth/"})
    assert "Token validation helpers" in str(result)
