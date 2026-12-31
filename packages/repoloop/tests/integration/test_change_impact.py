"""Integration tests for change impact analysis."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from repoloop.config import CacheConfig, EmbeddingsConfig, MCPConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.mcp_server.budget import estimate_tokens
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import build_index

pytestmark = pytest.mark.integration

FIXTURE_REPO = Path(__file__).resolve().parents[1] / "fixtures" / "sample_repo"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_change_impact(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    tests = repo / "tests"
    tests.mkdir()
    (tests / "test_tokens.py").write_text(
        "from src.auth.tokens import verify_token\n\n"
        "def test_verify_token():\n"
        "    assert verify_token('tok_123456789')\n",
        encoding="utf-8",
    )
    (repo / "src" / "auth" / "dup.py").write_text(
        "def verify_token(token: str) -> bool:\n    return False\n",
        encoding="utf-8",
    )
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
    db = tmp_path / "impact.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    tools = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)

    ambiguous = tools.get_change_impact("verify_token")
    assert "matches 2 symbols" in ambiguous
    assert "src/auth/tokens.py" in ambiguous and "src/auth/dup.py" in ambiguous

    out = tools.get_change_impact("verify_token", rel_path="src/auth/tokens.py", max_tokens=800)
    assert estimate_tokens(out) <= 800
    assert "DEFINITION" in out
    assert "src/auth/tokens.py:4-6 verify_token" in out
    assert "CALLERS" in out
    assert "src/auth/service.py" in out
    assert "[ambiguous]" in out
    assert "tests/test_tokens.py" in out
    assert "```" not in out

    missing = tools.get_change_impact("no_such_symbol")
    assert "No exact match" in missing
