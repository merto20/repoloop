import json
from pathlib import Path

import pytest

from repomem.index import MemoryIndex
from repomem.specbrief import get_ticket_brief
from repomem.store import MemoryStore


class _Proc:
    def __init__(self, payload: dict[str, object]) -> None:
        self.returncode = 0
        self.stdout = json.dumps(payload)
        self.stderr = ""


def test_github_issue_brief(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()

    def fake_run(command: list[str], check: bool, capture_output: bool, text: bool) -> _Proc:
        return _Proc(
            {
                "title": "Add memory bridge",
                "body": "Need passive gotchas.\n\n## Acceptance Criteria\n\n- Cap at 3 lines\n",
                "state": "OPEN",
                "labels": [{"name": "docs"}],
                "url": "https://github.com/acme/repo/issues/12",
            }
        )

    monkeypatch.setattr("repomem.specbrief.subprocess.run", fake_run)
    brief = get_ticket_brief(
        "#12",
        repo=repo,
        index=MemoryIndex(repo, MemoryStore(repo)),
    )
    assert "Add memory bridge" in brief
    assert "Cap at 3 lines" in brief
    assert "docs" in brief
