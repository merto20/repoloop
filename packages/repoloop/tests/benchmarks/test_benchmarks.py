"""Performance benchmarks for build, incremental update, compaction, packaging, and query latency."""

from __future__ import annotations

import statistics
import subprocess
import time
from pathlib import Path

import pytest

from repoloop.config import EmbeddingsConfig, RepoLoopConfig
from repoloop.embeddings.base import HashEmbedder
from repoloop.storage.builder import build_index, connect_lancedb
from repoloop.storage.maintenance import get_database_stats, optimize_database
from repoloop.storage.query import QueryEngine
from repoloop.sync.tar_packager import package_lance_dir


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.mark.benchmark
def test_benchmark_build_incremental_compaction_and_query(tmp_path: Path) -> None:
    repo = tmp_path / "bench_repo"
    (repo / "pkg").mkdir(parents=True)
    for i in range(60):
        (repo / "pkg" / f"mod_{i:03d}.py").write_text(
            f'"""Module {i}."""\n\n'
            f"class Service{i}:\n"
            f'    """Handles workflow {i}."""\n'
            f"    def process_{i}(self, payload: str) -> str:\n"
            f'        return f"handled-{i}:{{payload}}"\n\n'
            f"def helper_{i}(value: int) -> int:\n"
            f"    return value + {i}\n",
            encoding="utf-8",
        )

    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "bench@example.com")
    _git(repo, "config", "user.name", "Bench")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "seed 60 modules")

    db_path = tmp_path / "bench.lance"
    embedder = HashEmbedder(dims=64)
    cfg = RepoLoopConfig(
        repo_id="bench-repo",
        embeddings=EmbeddingsConfig(provider="hash", model="hash-v1", dims=64),
    )

    t0 = time.perf_counter()
    rep_full = build_index(repo, cfg, db_uri=db_path, embedder=embedder, optimize=False)
    full_ms = (time.perf_counter() - t0) * 1000.0
    assert rep_full.chunks_written >= 120

    # Incremental single-file update
    (repo / "pkg" / "mod_000.py").write_text(
        (repo / "pkg" / "mod_000.py").read_text(encoding="utf-8")
        + "\ndef extra_fast_path() -> bool:\n    return True\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "edit 1 file")

    t1 = time.perf_counter()
    rep_inc = build_index(repo, cfg, db_uri=db_path, embedder=embedder, optimize=False)
    inc_ms = (time.perf_counter() - t1) * 1000.0
    assert rep_inc.mode == "incremental"

    db = connect_lancedb(db_path)
    before_stats = {s.name: s for s in get_database_stats(db)}
    optimize_database(db)
    after_stats = {s.name: s for s in get_database_stats(db)}
    assert after_stats["chunks"].num_fragments <= before_stats["chunks"].num_fragments

    archive = package_lance_dir(db_path, tmp_path / "bench.lance.tar.zst")
    assert archive.compressed_bytes > 0

    engine = QueryEngine(db, embedder=embedder)
    latencies_ms: list[float] = []
    for q in ("Service42 process payload", "helper_15", "extra_fast_path", "workflow 10"):
        qs = time.perf_counter()
        res = engine.search_code(q, limit=5)
        latencies_ms.append((time.perf_counter() - qs) * 1000.0)
        assert res.hits

    p50_ms = statistics.median(latencies_ms)
    assert full_ms > 0 and inc_ms > 0 and p50_ms < 2000.0
