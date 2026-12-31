"""Map sessionattach runtime frames back through repoloop."""

from __future__ import annotations

from pathlib import Path

from repoloop.config import CacheConfig, EmbeddingsConfig, MCPConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import build_index

FIXTURE_REPO = (
    Path(__file__).resolve().parents[1]
    / "packages"
    / "repoloop"
    / "tests"
    / "fixtures"
    / "sample_repo"
)


def test_dap_stack_frames_map_through_repoloop(tmp_path: Path) -> None:
    cfg = RepoLoopConfig(
        embeddings=EmbeddingsConfig(provider="hash", dims=64),
        cache=CacheConfig(dir=tmp_path / "repoloop-cache"),
        mcp=MCPConfig(default_max_tokens=800, hard_max_tokens=2000, telemetry=False),
    )
    db = tmp_path / "frames.lance"
    embedder = HashEmbedder(dims=64)
    build_index(FIXTURE_REPO, cfg, db_uri=db, embedder=embedder, optimize=False)
    tools = RepoLoopToolbox(FIXTURE_REPO, cfg, db_uri=db, embedder=embedder, startup_sync=False)
    stack = "src/auth/service.py:18 authenticate\nsrc/auth/tokens.py:4 verify_token"
    mapped = tools.map_locations(traceback_text=stack, max_tokens=800)
    seeded = tools.get_task_context("", traceback_text=stack, max_tokens=800)
    assert "MAPPED" in mapped
    assert "authenticate" in mapped or "service.py" in mapped
    assert "PRIMARY" in seeded
