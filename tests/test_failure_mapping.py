"""Cross-package check: shellslim failure frames map through repoloop."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from repoloop.config import CacheConfig, EmbeddingsConfig, MCPConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import build_index
from shellslim.compress import compress_output

FIXTURE_REPO = (
    Path(__file__).resolve().parents[1]
    / "packages"
    / "repoloop"
    / "tests"
    / "fixtures"
    / "sample_repo"
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_shellslim_failure_maps_to_enclosing_symbol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHELLSLIM_CACHE_DIR", str(tmp_path / "shellslim-cache"))
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    tests = repo / "tests"
    tests.mkdir()
    failing = tests / "test_auth.py"
    failing.write_text(
        "from src.auth.service import AuthService\n\n"
        "def test_authenticate():\n"
        "    assert AuthService().authenticate('bad')\n",
        encoding="utf-8",
    )
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_auth.py", "-q", "--tb=short"],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    compressed = compress_output(
        "pytest tests/test_auth.py -q --tb=short",
        proc.stdout + proc.stderr,
        exit_code=proc.returncode,
        spill=True,
    )
    assert "FAIL" in compressed.text
    assert "test_auth.py:" in compressed.text

    cfg = RepoLoopConfig(
        embeddings=EmbeddingsConfig(provider="hash", dims=64),
        cache=CacheConfig(dir=tmp_path / "cache"),
        mcp=MCPConfig(default_max_tokens=800, hard_max_tokens=2000),
    )
    db = tmp_path / "cross.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    tools = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)

    mapped = tools.map_locations(traceback_text=compressed.text, max_tokens=800)
    assert "MAPPED" in mapped
    assert "test_authenticate" in mapped or "authenticate" in mapped

    bundled = tools.get_task_context("", traceback_text=compressed.text, max_tokens=800)
    assert "PRIMARY" in bundled
    assert "MAPPED" in bundled
