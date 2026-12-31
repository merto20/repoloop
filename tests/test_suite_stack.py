"""Cross-package audit: five real workflows fire every tool in the stack."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from docindex.indexer import sync_repo
from docindex.store import DocStore
from docindex.toolbox import DocIndexToolbox
from localcache.store import CacheStore
from localcache.toolbox import LocalCacheToolbox
from repoloop.config import CacheConfig, EmbeddingsConfig, MCPConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.mcp_server.tools import RepoLoopToolbox
from repoloop.storage.builder import build_index
from repoloop_core.suite import suite_stats
from repoloop_core.telemetry import SessionTelemetry
from repomem.toolbox import RepoMemToolbox
from sessionattach.toolbox import SessionAttachToolbox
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


def test_five_task_stack_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    tests = repo / "tests"
    tests.mkdir()
    (tests / "test_auth.py").write_text(
        "from src.auth.service import AuthService\n\n"
        "def test_authenticate():\n"
        "    assert AuthService().authenticate('bad')\n",
        encoding="utf-8",
    )
    spec = repo / "docs" / "specs"
    spec.mkdir(parents=True)
    (spec / "auth.md").write_text(
        "# Auth spec\n\nKeep authenticate strict.\n\n## Requirements\n\n- Reject short tokens\n",
        encoding="utf-8",
    )
    memory = repo / ".repomem"
    memory.mkdir()
    (memory / "events.jsonl").write_text(
        '{"id":"mem_0001","ts":"2026-12-31T00:00:00Z","kind":"gotcha","status":"active",'
        '"title":"Token length","text":"authenticate rejects short tokens.",'
        '"paths":["src/auth/service.py"],"symbols":["authenticate"],'
        '"tags":["auth"],"supersedes":null}\n',
        encoding="utf-8",
    )
    venv_pkg = repo / ".venv" / "lib" / "python3.12" / "site-packages" / "demo_lib"
    venv_pkg.mkdir(parents=True)
    (venv_pkg / "__init__.py").write_text(
        'def ping() -> str:\n    """Return pong."""\n    return "pong"\n',
        encoding="utf-8",
    )
    (repo / "uv.lock").write_text(
        'version = 1\n\n[[package]]\nname = "demo-lib"\nversion = "1.2.3"\n'
        'source = { registry = "https://pypi.org/simple" }\n',
        encoding="utf-8",
    )
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    monkeypatch.setenv("SHELLSLIM_CACHE_DIR", str(tmp_path / "shellslim"))
    monkeypatch.setenv("DOCINDEX_CACHE_DIR", str(tmp_path / "docindex"))
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "repomem"))
    monkeypatch.setenv("SESSIONATTACH_CACHE_DIR", str(tmp_path / "sessionattach"))
    monkeypatch.setenv("LOCALCACHE_CACHE_DIR", str(tmp_path / "localcache"))
    monkeypatch.setenv("REPOLOOP_CACHE_DIR", str(tmp_path / "repoloop-cache"))

    cfg = RepoLoopConfig(
        embeddings=EmbeddingsConfig(provider="hash", dims=64),
        cache=CacheConfig(dir=tmp_path / "repoloop-cache"),
        mcp=MCPConfig(default_max_tokens=800, hard_max_tokens=2000, telemetry=True),
        memory_file=".repomem/events.jsonl",
    )
    db = tmp_path / "suite.lance"
    embedder = HashEmbedder(dims=64)
    build_index(repo, cfg, db_uri=db, embedder=embedder, optimize=False)
    index_tools = RepoLoopToolbox(repo, cfg, db_uri=db, embedder=embedder, startup_sync=False)

    # Task 1: orient and start a coding task.
    mapped = index_tools.get_repo_map(path_prefix="src/auth/", max_tokens=400)
    bundle = index_tools.get_task_context("authenticate bearer token", max_tokens=800)
    assert "src/auth" in mapped or "service.py" in mapped
    assert "PRIMARY" in bundle

    # Task 2: compress a failing pytest run and map frames.
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_auth.py", "-q", "--tb=short"],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )
    compressed = compress_output(
        "pytest tests/test_auth.py -q --tb=short",
        proc.stdout + proc.stderr,
        exit_code=proc.returncode,
        spill=True,
    )
    frames = index_tools.map_locations(traceback_text=compressed.text, max_tokens=800)
    seeded = index_tools.get_task_context("", traceback_text=compressed.text, max_tokens=800)
    assert "FAIL" in compressed.text
    assert "MAPPED" in frames
    assert "PRIMARY" in seeded

    # Task 3: resolve a third-party signature from the local venv.
    store = DocStore(tmp_path / "docindex" / "registry.sqlite")
    sync_repo(repo, store)
    docs = DocIndexToolbox(store)
    resolved = docs.resolve_library("demo-lib", repo_path=str(repo))
    signature = docs.get_api_signature("pypi:demo-lib@1.2.3", "ping")
    assert "pypi:demo-lib@1.2.3" in resolved
    assert "ping" in signature

    # Task 4: precheck and recall a seeded gotcha.
    memory_tools = RepoMemToolbox(repo)
    pre = memory_tools.precheck(paths=["src/auth/service.py"])
    recalled = memory_tools.recall("token", max_tokens=400)
    catalog = memory_tools.catalog()
    audit = memory_tools.audit()
    remembered = index_tools.get_task_context("authenticate bearer token", max_tokens=800)
    assert "Token length" in pre
    assert "Token length" in recalled
    assert "Token length" in catalog
    assert "No audit findings." in audit
    assert "Token length" in remembered

    # Task 5: brief a local spec.
    brief = memory_tools.get_ticket_brief("docs/specs/auth.md")
    assert "Auth spec" in brief
    assert "Reject short tokens" in brief

    # Task 6: list already-running attach targets without launching a new session.
    listed = SessionAttachToolbox().list_targets(max_tokens=400)
    assert "chrome:" in listed or "tmux:" in listed or "db:" in listed or "dap:" in listed

    # Task 7: spill a large tool result and restore it by handle.
    cache_root = tmp_path / "localcache"
    cache_tools = LocalCacheToolbox(
        CacheStore(cache_root / "index.sqlite", cache_root / "blobs"),
        telemetry=SessionTelemetry(cache_root / "telemetry.sqlite", "default"),
    )
    put = cache_tools.cache_put(bundle, "get_task_context", session_id="suite", task_id="t1")
    handle = put.splitlines()[0].split("=", 1)[1]
    restored = cache_tools.cache_list(session_id="suite")
    sliced = cache_tools.cache_get(handle, max_tokens=200)
    assert "handle=lc_" in put
    assert handle in restored
    assert "PRIMARY" in sliced or "handle=" in sliced

    report = suite_stats(repo)
    assert "repoloop:" in report
    assert "shellslim:" in report
    assert "docindex:" in report
    assert "repomem:" in report
    assert "sessionattach:" in report
    assert "localcache:" in report
    assert "All tools fired." in report
    assert "saved" in report
