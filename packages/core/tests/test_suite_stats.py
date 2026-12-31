import hashlib
from pathlib import Path

import pytest

from repoloop_core.suite import suite_stats
from repoloop_core.telemetry import SessionTelemetry


def test_suite_stats_reports_all_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    shellslim = tmp_path / "shellslim"
    docindex = tmp_path / "docindex"
    repomem = tmp_path / "repomem"
    sessionattach = tmp_path / "sessionattach"
    localcache = tmp_path / "localcache"
    repoloop = tmp_path / "repoloop"
    monkeypatch.setenv("SHELLSLIM_CACHE_DIR", str(shellslim))
    monkeypatch.setenv("DOCINDEX_CACHE_DIR", str(docindex))
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(repomem))
    monkeypatch.setenv("SESSIONATTACH_CACHE_DIR", str(sessionattach))
    monkeypatch.setenv("LOCALCACHE_CACHE_DIR", str(localcache))
    monkeypatch.setenv("REPOLOOP_CACHE_DIR", str(repoloop))

    SessionTelemetry(shellslim / "telemetry.sqlite", "default").record(
        tool="shellslim",
        operation="pytest",
        input_tokens=700,
        output_tokens=70,
    )
    SessionTelemetry(docindex / "telemetry.sqlite", "default").record(
        tool="get_api_signature",
        operation="Table.search",
        output_tokens=80,
    )
    digest = hashlib.sha256(str(repo.resolve()).encode("utf-8")).hexdigest()[:16]
    SessionTelemetry(repomem / digest / "telemetry.sqlite", "default").record(
        tool="precheck",
        operation="AGENTS.md",
        output_tokens=40,
    )
    SessionTelemetry(sessionattach / "telemetry.sqlite", "default").record(
        tool="list_targets",
        operation="chrome",
        output_tokens=30,
    )
    SessionTelemetry(localcache / "telemetry.sqlite", "default").record(
        tool="cache_put",
        operation="repoloop",
        input_tokens=400,
        output_tokens=40,
    )
    checkout = hashlib.sha256(str(repo.resolve()).encode("utf-8")).hexdigest()
    summary = repoloop / "telemetry" / f"{checkout}.json"
    summary.parent.mkdir(parents=True)
    summary.write_text(
        '{"session":"s","total":{"calls":2,"tokens":120},"truncated":0,'
        '"tools":{"get_task_context":{"calls":1,"tokens":80},"map_locations":{"calls":1,"tokens":40}},'
        '"tasks":{},"repeats":0,"followups":0,"duplicate_tokens":0}',
        encoding="utf-8",
    )

    report = suite_stats(repo)
    assert "repoloop: 2 calls" in report
    assert "shellslim: 1 calls" in report
    assert "90% saved" in report
    assert "docindex: 1 calls" in report
    assert "repomem: 1 calls" in report
    assert "sessionattach: 1 calls" in report
    assert "localcache: 1 calls" in report
    assert "All tools fired." in report
