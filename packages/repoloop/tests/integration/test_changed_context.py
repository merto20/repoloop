"""Integration tests for Git-aware changed context."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from repoloop.config import CacheConfig, EmbeddingsConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.mcp_server.budget import estimate_tokens
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import build_index

pytestmark = pytest.mark.integration

FIXTURE_REPO = Path(__file__).resolve().parents[1] / "fixtures" / "sample_repo"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_changed_context(tmp_path: Path) -> None:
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
    db = tmp_path / "changed.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    tools = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)

    clean = tools.get_changed_context()
    assert "No local changes." in clean

    tokens = repo / "src" / "auth" / "tokens.py"
    tokens.write_text(
        tokens.read_text(encoding="utf-8")
        + "\n\ndef refresh_token(token: str) -> str:\n    return token\n",
        encoding="utf-8",
    )
    service = repo / "src" / "auth" / "service.py"
    service.write_text(
        service.read_text(encoding="utf-8").replace(
            "return verify_token(token)", "return verify_token(token) and True"
        ),
        encoding="utf-8",
    )

    out = tools.get_changed_context(max_tokens=800)
    assert estimate_tokens(out) <= 800
    assert "MODIFIED src/auth/tokens.py" in out
    assert "+ refresh_token" in out
    assert "~ AuthService.authenticate" in out

    hunks = tools.get_changed_context(detail="hunks", max_tokens=800)
    assert "@@" in hunks
    assert "inspect working copy" not in hunks

    (repo / "src" / "auth" / "added.py").write_text(
        "def helper():\n    return 1\n", encoding="utf-8"
    )
    added_hunks = tools.get_changed_context(detail="hunks", max_tokens=800)
    assert "ADDED src/auth/added.py" in added_hunks
    assert "(new file)" in added_hunks

    live = tools.get_symbol_source("refresh_token", rel_path="src/auth/tokens.py")
    assert "def refresh_token" in live
    outline = tools.get_file_outline("src/auth/tokens.py", detail="skeleton")
    assert "refresh_token" in outline

    bad = tools.get_changed_context(since="--output=x")
    assert "Invalid since revision." in bad
