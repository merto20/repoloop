"""Integration tests for Mode B FS/S3 snapshot sync, LRU cache, MCP toolbox/server, and CLI doctor."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from repoloop.cli import app
from repoloop.config import CacheConfig, EmbeddingsConfig, RepoLoopConfig, StorageConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.mcp_server.budget import estimate_tokens
from repoloop.mcp_server.server import create_mcp_server
from repoloop.mcp_server.telemetry import summary_path
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import build_index
from repoloop.sync.base import pull_snapshot, push_snapshot
from repoloop.sync.cache import SnapshotCache
from repoloop.sync.fs_store import FilesystemSnapshotStore
from repoloop.sync.gh_release_store import GitHubReleaseSnapshotStore
from repoloop.sync.s3_store import S3SnapshotStore, build_direct_s3_uri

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


class _FakeS3Error(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class _InMemoryS3Client:
    """Minimal boto3-compatible S3 stub for testing S3SnapshotStore round-trips."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        if (Bucket, Key) not in self.objects:
            raise _FakeS3Error("NoSuchKey")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def put_object(self, Bucket: str, Key: str, Body: bytes, **_kwargs: Any) -> None:
        self.objects[(Bucket, Key)] = Body

    def upload_file(self, Filename: str, Bucket: str, Key: str) -> None:
        self.objects[(Bucket, Key)] = Path(Filename).read_bytes()

    def download_file(self, Bucket: str, Key: str, Filename: str) -> None:
        if (Bucket, Key) not in self.objects:
            raise _FakeS3Error("NoSuchKey")
        Path(Filename).write_bytes(self.objects[(Bucket, Key)])

    def delete_object(self, Bucket: str, Key: str) -> None:
        self.objects.pop((Bucket, Key), None)

    def get_paginator(self, _op: str) -> Any:
        outer = self

        class _Pag:
            def paginate(self, Bucket: str, Prefix: str) -> list[dict[str, Any]]:
                contents = [
                    {"Key": k} for (b, k) in outer.objects if b == Bucket and k.startswith(Prefix)
                ]
                return [{"Contents": contents}]

        return _Pag()


@pytest.mark.integration
def test_mode_b_fs_roundtrip_lru_cache_and_mcp_tools(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    remote_store_dir = tmp_path / "nas_share"
    cache_dir = tmp_path / "workstation_cache"
    staging_db = tmp_path / "staging.lance"

    embedder = HashEmbedder(dims=64)
    cfg = RepoLoopConfig(
        repo_id="demo-repo",
        mode="snapshot",
        storage=StorageConfig(uri=str(remote_store_dir), adapter="fs"),
        embeddings=EmbeddingsConfig(provider="hash", model="hash-v1", dims=64),
        cache=CacheConfig(dir=cache_dir, max_snapshots=2),
    )

    store = FilesystemSnapshotStore(remote_store_dir)
    cache = SnapshotCache(cache_dir, max_snapshots=2)

    # Push 3 commits and pull each -> LRU cache must keep only max_snapshots=2
    shas: list[str] = []
    for i in range(3):
        (repo / f"note_{i}.md").write_text(
            f"# Note {i}\nContent for commit {i}\n", encoding="utf-8"
        )
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", f"commit {i}")
        rep = build_index(repo, cfg, db_uri=staging_db, embedder=embedder)
        shas.append(rep.meta.commit_sha)
        push_res = push_snapshot(staging_db, cfg, store=store)
        assert push_res.manifest.commit_sha == rep.meta.commit_sha

        pull_res = pull_snapshot("demo-repo", cfg, store=store, cache=cache)
        assert pull_res.downloaded is True
        assert pull_res.local_lance_dir is not None and pull_res.local_lance_dir.is_dir()

    cached = cache.list_snapshots("demo-repo")
    assert len(cached) == 2
    assert {c.commit_sha for c in cached} == {shas[1], shas[2]}

    # Second pull of same SHA is a cache hit (downloaded=False)
    pull_again = pull_snapshot("demo-repo", cfg, store=store, cache=cache)
    assert pull_again.downloaded is False

    # Exercise all 5 MCP tools through RepoLoopToolbox against the pulled cache
    toolbox = RepoLoopToolbox(repo, cfg, embedder=embedder, startup_sync=True)
    search_out = toolbox.search_code("AuthService authenticate")
    assert "src/auth/service.py:" in search_out

    sym_out = toolbox.find_symbol("AuthService")
    assert "AuthService" in sym_out

    outline_out = toolbox.get_file_outline("src/auth/service.py")
    assert "AuthService.authenticate" in outline_out

    deps_out = toolbox.get_dependencies("src/auth/service.py", direction="upstream", depth=1)
    assert "src/auth/tokens.py" in deps_out

    status_out = toolbox.index_status(refresh=True)
    assert "demo-repo" in status_out
    assert "synced" in status_out

    # Verify MCPServer registers all 5 tools cleanly
    server = create_mcp_server(repo, cfg, startup_sync=False)
    assert server is not None


@pytest.mark.integration
def test_progressive_search_detail(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    db = tmp_path / "search.lance"
    cfg = RepoLoopConfig(embeddings=EmbeddingsConfig(provider="hash", dims=64))
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder)
    toolbox = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)
    path = "src/auth/service.py"
    with (repo / path).open("a", encoding="utf-8") as file:
        file.write("\n# local edit\n")

    minimal = toolbox.search_code("authenticate", path_prefix=path)
    signature = toolbox.search_code("authenticate", path_prefix=path, detail="signature")
    full = toolbox.search_code("authenticate", path_prefix=path, detail="full")
    for output in (minimal, signature, full):
        assert f"{path}:9-11" in output
        assert "AuthService.authenticate" in output
        assert "[DIRTY]" in output
    assert "def authenticate" not in minimal
    assert "def authenticate(self, token: str) -> bool:" in signature
    assert "Validate bearer token" in signature
    assert "return verify_token(token)" in full
    assert "```python" in full
    for output in (minimal, signature):
        assert "return verify_token(token)" not in output
        assert "```" not in output

    module = toolbox.search_code(
        "verify_token", path_prefix=path, kind="module", detail="signature"
    )
    assert "module" in module
    assert "from .tokens import" not in module

    skeleton = toolbox.get_file_outline(path, detail="skeleton")
    assert skeleton.count(path) == 1
    assert f"{path} [DIRTY]" in skeleton
    assert "6-15 class AuthService:" in skeleton
    assert "9-11     def authenticate(self, token: str) -> bool:" in skeleton
    assert "18-20 def create_default_service() -> AuthService:" in skeleton
    assert "Validate bearer token" not in skeleton
    assert "return verify_token" not in skeleton
    assert len(skeleton) < len(toolbox.get_file_outline(path))
    assert "No matching symbols" in toolbox.get_file_outline("missing.py", detail="skeleton")
    limited = toolbox.get_file_outline(path, detail="skeleton", max_tokens=80)
    assert estimate_tokens(limited) <= 80
    assert "omitted" in limited and "[DIRTY]" in limited

    for response in (
        toolbox.search_code("authenticate", detail="full", max_tokens=80),
        toolbox.find_symbol("AuthService", max_tokens=80),
        toolbox.get_file_outline(path, max_tokens=80),
        toolbox.get_dependencies(path, max_tokens=80),
        toolbox.index_status(max_tokens=80),
    ):
        assert estimate_tokens(response) <= 80
        assert "dirty" in response
        assert "Warning:" in response


@pytest.mark.integration
def test_session_stats(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    cache = tmp_path / "cache"
    cfg = RepoLoopConfig(
        embeddings=EmbeddingsConfig(provider="hash", dims=64), cache=CacheConfig(dir=cache)
    )
    db = tmp_path / "stats.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder)
    snapshot = summary_path(cache, repo)
    path = "src/auth/service.py"
    disabled = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder)
    baseline = disabled.search_code("authenticate", detail="full")
    assert not snapshot.exists()

    cfg.mcp.telemetry = True
    tools = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder)
    first = tools.search_code("authenticate", detail="full", task_id="private-task")
    assert first == baseline
    assert tools.search_code("authenticate", detail="full", task_id="private-task") == first
    short = tools.search_code("authenticate", max_tokens=1, task_id="private-task")
    rest = [
        tools.find_symbol("AuthService"),
        tools.get_file_outline(path),
        tools.get_dependencies(path),
        tools.index_status(),
    ]
    raw = snapshot.read_text()
    for private in ("private-task", "authenticate", "AuthService", path, "verify_token"):
        assert private not in raw
    data = json.loads(raw)
    total = sum(estimate_tokens(text) for text in [first, first, short, *rest])
    assert data["total"] == {"calls": 7, "tokens": total}
    assert data["tasks"]["1"]["calls"] == 3
    assert data["tasks"]["0"]["calls"] == 4
    assert len(data["tools"]) == len(data["largest"]) == 5
    assert data["repeats"] == data["followups"] == 1
    assert data["duplicate_tokens"] == estimate_tokens(first)
    assert data["truncated"] >= 1

    result = CliRunner().invoke(
        app,
        ["stats", "--session", "--repo", str(repo)],
        env={"REPOLOOP_CACHE_DIR": str(cache), "REPOLOOP_MCP_INPUT_USD_PER_MILLION": "3"},
    )
    assert result.exit_code == 0, result.output
    assert "Calls: 7" in result.output
    assert f"${total * 3 / 1_000_000:.6f}" in result.output
    assert "search_code: 3 calls" in result.output

    # A new server starts a fresh session, even for the same checkout.
    RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder).index_status()
    latest = json.loads(snapshot.read_text())
    assert latest["session"] != data["session"]
    assert latest["total"]["calls"] == 1

    # An unwritable telemetry directory must not turn a successful tool into an error.
    cfg.cache.dir = tmp_path / "not-a-directory"
    cfg.cache.dir.touch()
    blocked = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder)
    assert blocked.search_code("authenticate", detail="full") == baseline


@pytest.mark.integration
def test_s3_store_roundtrip_and_cli_doctor(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    staging_db = tmp_path / "staging.lance"
    cache_dir = tmp_path / "cache"
    embedder = HashEmbedder(dims=64)

    cfg = RepoLoopConfig(
        repo_id="s3-repo",
        mode="snapshot",
        storage=StorageConfig(uri="s3://test-bucket/repoloop", adapter="s3"),
        embeddings=EmbeddingsConfig(provider="hash", model="hash-v1", dims=64),
        cache=CacheConfig(dir=cache_dir, max_snapshots=3),
    )

    build_index(repo, cfg, db_uri=staging_db, embedder=embedder)

    fake_s3 = _InMemoryS3Client()
    s3_store = S3SnapshotStore("test-bucket", prefix="repoloop", client=fake_s3)
    push_res = push_snapshot(staging_db, cfg, store=s3_store)
    assert s3_store.list_artifacts("s3-repo") == [push_res.artifact_rel_path]

    cache = SnapshotCache(cache_dir, max_snapshots=3)
    pull_res = pull_snapshot("s3-repo", cfg, store=s3_store, cache=cache)
    assert pull_res.downloaded is True
    assert pull_res.local_lance_dir is not None

    assert (
        build_direct_s3_uri("my-bucket", "repoloop", "s3-repo")
        == "s3://my-bucket/repoloop/s3-repo/db/"
    )

    gh_store = GitHubReleaseSnapshotStore.from_uri("gh://acme/repoloop")
    assert gh_store._owner == "acme"
    assert gh_store._repo == "repoloop"

    # CLI end-to-end smoke: build, status, stats, query, doctor
    (repo / ".repoloop.toml").write_text(
        'repo_id = "cli-repo"\n[embeddings]\nprovider = "hash"\nmodel = "hash-v1"\ndims = 64\n',
        encoding="utf-8",
    )
    runner = CliRunner()
    res_build = runner.invoke(app, ["build", "--repo", str(repo)])
    assert res_build.exit_code == 0, res_build.output

    res_status = runner.invoke(app, ["status", "--repo", str(repo)])
    assert res_status.exit_code == 0, res_status.output
    assert "cli-repo" in res_status.output

    res_query = runner.invoke(app, ["query", "verify token", "--repo", str(repo)])
    assert res_query.exit_code == 0, res_query.output
    assert "src/auth/" in res_query.output

    res_stats = runner.invoke(app, ["stats", "--repo", str(repo)])
    assert res_stats.exit_code == 0, res_stats.output

    res_doctor = runner.invoke(app, ["doctor", "--repo", str(repo)])
    assert res_doctor.exit_code == 0, res_doctor.output
    assert "Tables verified" in res_doctor.output
