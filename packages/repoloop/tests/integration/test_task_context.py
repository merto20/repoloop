"""Integration tests for task context bundles."""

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
from repoloop.storage.query import is_test_path

pytestmark = pytest.mark.integration

FIXTURE_REPO = Path(__file__).resolve().parents[1] / "fixtures" / "sample_repo"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_is_test_path() -> None:
    assert is_test_path("tests/test_auth.py")
    assert is_test_path("pkg/auth_test.go")
    assert is_test_path("web/client.test.ts")
    assert not is_test_path("src/auth/service.py")
    assert not is_test_path("contest.py")


def test_task_context_bundle(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    tests = repo / "tests"
    tests.mkdir()
    (tests / "test_auth.py").write_text(
        "from src.auth.service import AuthService\n\n"
        "def test_authenticate():\n"
        "    assert AuthService().authenticate('tok_123456789')\n",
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
    db = tmp_path / "task.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    tools = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)

    out = tools.get_task_context("authenticate bearer token", max_tokens=800)
    assert estimate_tokens(out) <= 800
    assert "PRIMARY" in out
    assert "SOURCE" in out
    assert "authenticate" in out
    assert "tests/test_auth.py" in out
    assert out.index("PRIMARY") < out.index("SOURCE")

    tight = tools.get_task_context("authenticate bearer token", max_tokens=80)
    assert estimate_tokens(tight) <= 80
    assert "PRIMARY" in tight or "omitted" in tight


def test_map_locations_and_task_context_from_frames(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    tests = repo / "tests"
    tests.mkdir()
    (tests / "test_auth.py").write_text(
        "from src.auth.service import AuthService\n\n"
        "def test_authenticate():\n"
        "    assert AuthService().authenticate('tok_123456789')\n",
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
    db = tmp_path / "map.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    tools = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)

    mapped = tools.map_locations(
        ["src/auth/service.py:10", "tests/test_auth.py:3"],
        max_tokens=800,
    )
    assert "MAPPED" in mapped
    assert "authenticate" in mapped
    assert "test_authenticate" in mapped
    assert "[resolved]" in mapped

    traceback = (
        '  File "src/auth/service.py", line 10, in authenticate\n'
        "tests/test_auth.py:4: in test_authenticate\n"
    )
    bundled = tools.get_task_context(
        "",
        traceback_text=traceback,
        max_tokens=800,
    )
    assert "PRIMARY" in bundled
    assert "MAPPED" in bundled
    assert "authenticate" in bundled
    assert "SOURCE" in bundled


def test_task_context_attaches_memory_lines(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    memory = repo / ".repomem"
    memory.mkdir()
    (memory / "events.jsonl").write_text(
        '{"id":"mem_0001","ts":"2026-12-31T00:00:00Z","kind":"gotcha","status":"active",'
        '"title":"Token length","text":"authenticate rejects short tokens.",'
        '"paths":["src/auth/service.py"],"symbols":["AuthService.authenticate"],'
        '"tags":["auth"],"supersedes":null}\n',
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
        memory_file=".repomem/events.jsonl",
    )
    db = tmp_path / "memory.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    tools = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)

    out = tools.get_task_context("authenticate bearer token", max_tokens=800)
    assert "MEMORY" in out
    assert "Token length" in out
    impact = tools.get_change_impact("authenticate", rel_path="src/auth/service.py")
    assert "MEMORY" in impact
    assert "short tokens" in impact
