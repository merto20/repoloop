"""Integration tests for opt-in session context deduplication."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from repoloop.config import CacheConfig, EmbeddingsConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import build_index

pytestmark = pytest.mark.integration

FIXTURE_REPO = Path(__file__).resolve().parents[1] / "fixtures" / "sample_repo"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_session_dedup(tmp_path: Path) -> None:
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
    db = tmp_path / "seen.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    tools = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)

    assert "session_id is required" in tools.search_code("verify_token", exclude_seen=True)

    first = tools.search_code(
        "verify_token",
        path_prefix="src/auth/tokens.py",
        detail="full",
        session_id="s1",
        exclude_seen=True,
        max_tokens=800,
    )
    assert "return token.startswith" in first
    assert "[previously returned]" not in first

    second = tools.search_code(
        "verify_token",
        path_prefix="src/auth/tokens.py",
        detail="full",
        session_id="s1",
        exclude_seen=True,
        max_tokens=800,
    )
    assert "[previously returned]" in second
    assert "return token.startswith" not in second

    refreshed = tools.search_code(
        "verify_token",
        path_prefix="src/auth/tokens.py",
        detail="full",
        session_id="s1",
        exclude_seen=True,
        force_refresh=True,
        max_tokens=800,
    )
    assert "return token.startswith" in refreshed

    again = tools.get_symbol_source(
        "verify_token",
        session_id="s1",
        exclude_seen=True,
        reset_context=True,
        max_tokens=800,
    )
    assert "return token.startswith" in again
    repeated = tools.get_symbol_source(
        "verify_token", session_id="s1", exclude_seen=True, max_tokens=800
    )
    assert "[previously returned]" in repeated
    assert "return token.startswith" not in repeated

    other = tools.search_code(
        "verify_token",
        path_prefix="src/auth/tokens.py",
        detail="full",
        session_id="s2",
        exclude_seen=True,
        max_tokens=800,
    )
    assert "return token.startswith" in other

    # Signature-only search must not mark unseen source lines as returned.
    sig = tools.search_code(
        "verify_token",
        path_prefix="src/auth/tokens.py",
        detail="signature",
        session_id="s3",
        exclude_seen=True,
        max_tokens=800,
    )
    assert "def verify_token" in sig
    full_after_sig = tools.get_symbol_source(
        "verify_token",
        session_id="s3",
        exclude_seen=True,
        max_tokens=800,
    )
    assert "return token.startswith" in full_after_sig
    assert "[previously returned]" not in full_after_sig
