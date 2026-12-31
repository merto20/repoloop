"""Integration tests for exact symbol source retrieval."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from repoloop.config import (
    CacheConfig,
    ChunkingConfig,
    DiscoveryConfig,
    EmbeddingsConfig,
    MCPConfig,
    RepoLoopConfig,
)
from repoloop.discovery import is_excluded_path
from repoloop.embeddings.base import HashEmbedder
from repoloop.mcp_server.budget import estimate_tokens
from repoloop.mcp_server.server import create_mcp_server
from repoloop.mcp_server.telemetry import summary_path
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import build_index
from repoloop.storage.source import _read_working_copy

pytestmark = pytest.mark.integration

FIXTURE_REPO = Path(__file__).resolve().parents[1] / "fixtures" / "sample_repo"
LONG_BODY = [f"    value_{i} = compute({i})" for i in range(120)]
LONG_SOURCE = "\n".join(["def long_job(compute):", *LONG_BODY, "    return value_0"])


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _body(output: str) -> str:
    return output.split("```python\n", 1)[1].rsplit("\n```", 1)[0]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, root)
    (root / "jobs.py").write_text(f"{LONG_SOURCE}\n\n\ndef shared():\n    return 1\n")
    (root / "other.py").write_bytes(b"def shared():\r\n    return '```'\r\n")
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Tester")
    _git(root, "config", "core.autocrlf", "false")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "initial")
    return root


@pytest.fixture
def cfg(tmp_path: Path) -> RepoLoopConfig:
    return RepoLoopConfig(
        embeddings=EmbeddingsConfig(provider="hash", dims=64),
        cache=CacheConfig(dir=tmp_path / "cache"),
        chunking=ChunkingConfig(max_chunk_tokens=100, overlap_lines=5),
        mcp=MCPConfig(default_max_tokens=500, hard_max_tokens=5000),
    )


@pytest.fixture
def tools(repo: Path, cfg: RepoLoopConfig, tmp_path: Path) -> RepoLoopToolbox:
    db = tmp_path / "source.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    return RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)


def test_returns_exact_source(repo: Path, tools: RepoLoopToolbox) -> None:
    out = tools.get_symbol_source("verify_token")
    expected = "\n".join((repo / "src/auth/tokens.py").read_text().splitlines()[3:6])
    assert "src/auth/tokens.py:4-6 `verify_token` (function)" in out
    assert _body(out) == expected

    # A whole class, including lines between methods that chunks skip.
    cls = tools.get_symbol_source("UserClient")
    source = (repo / "web/client.ts").read_text().splitlines()[7:13]
    assert "\n".join(source) in cls

    method = tools.get_symbol_source("AuthService.authenticate")
    assert "return verify_token(token)" in method and "revoke" not in method

    # Longer than the 25-line search snippet cap and split across several chunks.
    assert _body(tools.get_symbol_source("long_job", max_tokens=5000)) == LONG_SOURCE

    # Surrounding context_lines includes lines above/below for edit-ready output.
    with_ctx = tools.get_symbol_source("verify_token", context_lines=3)
    assert '"""Token validation helpers."""' in with_ctx
    assert "src/auth/tokens.py:1-6" in with_ctx


def test_named_sections(tools: RepoLoopToolbox) -> None:
    out = tools.get_symbol_source("Authentication Flow")
    assert "## Authentication Flow" in out and "Worker Pipeline" not in out
    assert "engine: lancedb" in tools.get_symbol_source("database")


def test_ambiguous_and_missing(tools: RepoLoopToolbox) -> None:
    out = tools.get_symbol_source("shared")
    assert "matches 2 symbols" in out
    assert "jobs.py:125-126 shared" in out and "other.py:1-2 shared" in out
    assert "return" not in out

    picked = tools.get_symbol_source("shared", rel_path="./other.py")
    assert "````python\ndef shared():\n    return '```'\n````" in picked
    assert "return 1" in tools.get_symbol_source("shared", line=126)
    assert "return 1" in tools.get_symbol_source("shared", from_line=126)

    missing = tools.get_symbol_source("verify")
    assert "No exact match" in missing and "verify_token" in missing
    assert "must be within 4-6" in tools.get_symbol_source("verify_token", from_line=1)


def test_truncation_continues(tools: RepoLoopToolbox) -> None:
    collected: list[str] = []
    cursor: int | None = None
    for _ in range(20):
        out = tools.get_symbol_source("long_job", from_line=cursor, max_tokens=300)
        assert estimate_tokens(out) <= 300
        collected.extend(_body(out).split("\n"))
        match = re.search(r"continue with from_line=(\d+)", out)
        if not match:
            break
        cursor = int(match.group(1))
    assert "\n".join(collected) == LONG_SOURCE

    for limit in (1, 5, 20, 40):
        assert estimate_tokens(tools.get_symbol_source("long_job", max_tokens=limit)) <= limit


def test_dirty_file_serves_working_copy(repo: Path, tools: RepoLoopToolbox) -> None:
    edited = LONG_SOURCE.replace("return value_0", "return value_1")
    (repo / "jobs.py").write_text(f"{edited}\n\n\ndef shared():\n    return 1\n")
    out = tools.get_symbol_source("long_job", max_tokens=5000)
    assert "[DIRTY]" in out
    assert _body(out) == edited

    (repo / "jobs.py").write_text("# edited\n")
    missing = tools.get_symbol_source("long_job", max_tokens=5000)
    assert "No exact match" in missing


def test_falls_back_to_chunks(
    repo: Path, tools: RepoLoopToolbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("repoloop.storage.source.read_git_blob", lambda *args: None)
    (repo / "jobs.py").unlink()
    (repo / "web/client.ts").unlink()
    assert _body(tools.get_symbol_source("long_job", max_tokens=5000)) == LONG_SOURCE
    partial = tools.get_symbol_source("UserClient")
    assert "partial source" in partial
    assert "... [lines 13-13 unavailable]" in partial
    assert "return formatLabel(profile.email);" in partial


def test_excluded_and_escaping_paths(
    repo: Path, cfg: RepoLoopConfig, tools: RepoLoopToolbox, tmp_path: Path
) -> None:
    target = repo / "src/auth/tokens.py"
    outside = tmp_path / "outside.py"
    shutil.move(target, outside)
    target.symlink_to(outside)
    indexed = tools.engine.get_indexed_file("src/auth/tokens.py")
    assert indexed is not None
    assert _read_working_copy(repo, indexed) is None
    assert is_excluded_path("../outside.py") and is_excluded_path("/etc/hosts")
    assert is_excluded_path(".env")

    cfg.discovery = DiscoveryConfig(extra_excludes=["src/auth/"])
    blocked = RepoLoopToolbox(repo, cfg, db_uri=tools.active_uri, startup_sync=False)
    out = blocked.get_symbol_source("verify_token")
    assert "unavailable" in out and "tok_" not in out


async def test_mcp_registration_and_telemetry(
    repo: Path, cfg: RepoLoopConfig, tools: RepoLoopToolbox
) -> None:
    cfg.mcp.telemetry = True
    server = create_mcp_server(repo, cfg, db_uri=tools.active_uri, startup_sync=False)
    result = await server.call_tool("get_symbol_source", {"name": "long_job", "max_tokens": 200})
    assert "continue with from_line=" in str(result)
    data = json.loads(summary_path(cfg.cache.dir, repo).read_text())
    assert data["tools"]["get_symbol_source"]["calls"] == 1
    assert data["truncated"] == 1
