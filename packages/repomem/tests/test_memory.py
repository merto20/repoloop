from pathlib import Path

import pytest

from repoloop_core.tokens import estimate_tokens
from repomem.store import MemoryStore
from repomem.toolbox import RepoMemToolbox


def test_remember_recall_precheck_and_resolve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepoMemToolbox(repo)
    stored = tools.remember(
        "gotcha",
        "Dirty files",
        "Read the working tree when a file is dirty.",
        paths=["AGENTS.md"],
        symbols=["get_symbol_source"],
    )
    assert "mem_0001" in stored
    recalled = tools.recall("dirty", max_tokens=400)
    assert estimate_tokens(recalled) <= 400
    assert "Dirty files" in recalled
    pre = tools.precheck(paths=["AGENTS.md"])
    assert "gotcha" in pre
    resolved = tools.resolve("mem_0001", status="obsolete", note="no longer true")
    assert "mem_0002" in resolved
    assert "No matching memories." in tools.recall("dirty")
    assert MemoryStore(repo).active() == []


def test_local_spec_brief(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    spec = repo / "docs" / "specs"
    spec.mkdir(parents=True)
    (spec / "memory.md").write_text(
        "# Memory spec\n\n"
        "Keep project gotchas in git.\n\n"
        "## Requirements\n\n"
        "- Append-only JSONL\n\n"
        "## Acceptance Criteria\n\n"
        "- Recall stays under 400 tokens\n",
        encoding="utf-8",
    )
    tools = RepoMemToolbox(repo)
    brief = tools.get_ticket_brief("docs/specs/memory.md")
    assert "Memory spec" in brief
    assert "Append-only JSONL" in brief
    listed = tools.list_open_specs(query="memory")
    assert "docs/specs/memory.md" in listed
