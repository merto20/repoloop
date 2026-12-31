"""Catalog, audit, reflect, mine, and session-flag coverage."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from repomem.session import clear_edit_flag, edit_flag_set, mark_edited
from repomem.store import MemoryStore
from repomem.toolbox import RepoMemToolbox


def test_catalog_groups_active_titles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepoMemToolbox(repo)
    tools.remember("gotcha", "Ampersand replacement", "Keep the escape sequence.", paths=["a.py"])
    tools.remember("decision", "Use Mode B", "Snapshots travel more safely.", paths=["docs.md"])
    catalog = tools.catalog()
    assert "gotcha:" in catalog
    assert "Ampersand replacement" in catalog
    assert "decision:" in catalog
    assert "Use Mode B" in catalog


def test_audit_reports_stale_path_and_apply_marks_obsolete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    live = repo / "live.py"
    live.write_text("def keep() -> None:\n    return None\n", encoding="utf-8")
    tools = RepoMemToolbox(repo)
    tools.remember(
        "gotcha", "Live symbol", "keep still exists.", paths=["live.py"], symbols=["keep"]
    )
    tools.remember(
        "failed_attempt",
        "Missing file",
        "This path was deleted.",
        paths=["gone.py"],
        symbols=["gone"],
    )
    tools.remember(
        "gotcha",
        "Wrong file link",
        "keep lives in live.py, not other.py.",
        paths=["live.py"],
        symbols=["missing_here"],
    )
    (repo / "other.py").write_text(
        "def missing_here() -> None:\n    return None\n", encoding="utf-8"
    )
    report = tools.audit()
    assert "stale_path" in report
    assert "gone.py" in report
    assert "symbol_mismatch" in report
    applied = tools.audit(apply=True)
    assert "applied:" in applied
    active = MemoryStore(repo).active()
    assert [event.title for event in active] == ["Live symbol", "Wrong file link"]


def test_audit_flags_duplicate_and_repeated_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "git.py").write_text("def parse() -> None:\n    return None\n", encoding="utf-8")
    tools = RepoMemToolbox(repo)
    tools.remember(
        "gotcha", "Porcelain status", "Parse --short.", paths=["git.py"], symbols=["parse"]
    )
    tools.remember("gotcha", "Porcelain status", "Still parse --short.", paths=["git.py"])
    tools.remember("failed_attempt", "Short status", "Missed porcelain.", paths=["git.py"])
    tools.remember("failed_attempt", "Short status", "Missed porcelain again.", paths=["git.py"])
    report = tools.audit()
    assert "duplicate" in report
    assert "promote" in report


def test_reflect_skips_trivia_and_duplicate_titles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepoMemToolbox(repo)
    skipped = tools.reflect("gotcha", "Tiny", "too short")
    assert "Skipped trivial" in skipped
    stored = tools.reflect(
        "gotcha",
        "Dirty files",
        "Read the working tree when a file is dirty.",
        paths=["AGENTS.md"],
    )
    assert "mem_0001" in stored
    duplicate = tools.reflect(
        "gotcha",
        "Dirty files",
        "Read the working tree when a file is dirty.",
    )
    assert "Skipped duplicate" in duplicate


def test_mine_proposes_corrections_and_writes_named_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    transcripts = tmp_path / "transcripts" / "abc"
    transcripts.mkdir(parents=True)
    payload = {
        "role": "user",
        "message": {
            "content": [
                {
                    "type": "text",
                    "text": "<user_query>\nDon't use grep on indexed files; use repoloop instead.\n</user_query>",
                }
            ]
        },
    }
    (transcripts / "abc.jsonl").write_text(json.dumps(payload) + "\n", encoding="utf-8")
    tools = RepoMemToolbox(repo)
    proposed = tools.mine(transcripts_dir=str(tmp_path / "transcripts"))
    assert "cand_001" in proposed
    assert "correction" in proposed
    written = tools.mine(transcripts_dir=str(tmp_path / "transcripts"), write_ids=["cand_001"])
    assert "wrote: mem_0001" in written
    recalled = tools.recall("repoloop")
    assert "Don't use grep" in recalled


def test_mine_reads_copilot_user_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    transcripts = tmp_path / "copilot"
    transcripts.mkdir()
    payload = {
        "type": "user.message",
        "data": {"content": "Always prefer repoloop for indexed repository files."},
    }
    (transcripts / "session.jsonl").write_text(json.dumps(payload) + "\n", encoding="utf-8")
    tools = RepoMemToolbox(repo)
    proposed = tools.mine(transcripts_dir=str(transcripts))
    assert "cand_001" in proposed
    assert "preference" in proposed
    assert "Always prefer repoloop" in proposed


def test_mine_reads_claude_user_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    transcripts = tmp_path / "claude"
    transcripts.mkdir()
    payload = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": "Always prefer repoloop for indexed repository files.",
                }
            ],
        },
    }
    (transcripts / "session.jsonl").write_text(json.dumps(payload) + "\n", encoding="utf-8")
    tools = RepoMemToolbox(repo)
    proposed = tools.mine(transcripts_dir=str(transcripts))
    assert "cand_001" in proposed
    assert "preference" in proposed
    assert "Always prefer repoloop" in proposed


def test_mine_reads_antigravity_user_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    transcripts = tmp_path / "logs"
    transcripts.mkdir()
    payload = {
        "type": "USER_INPUT",
        "source": "USER_EXPLICIT",
        "content": (
            "<USER_REQUEST>\nAlways prefer repoloop for indexed repository files.\n"
            "</USER_REQUEST>\n<ADDITIONAL_METADATA>cwd</ADDITIONAL_METADATA>"
        ),
    }
    (transcripts / "transcript_full.jsonl").write_text(json.dumps(payload) + "\n", encoding="utf-8")
    (transcripts / "transcript.jsonl").write_text(
        json.dumps({"type": "USER_INPUT", "content": "ignore truncated copy"}) + "\n",
        encoding="utf-8",
    )
    tools = RepoMemToolbox(repo)
    proposed = tools.mine(transcripts_dir=str(transcripts))
    assert "cand_001" in proposed
    assert "preference" in proposed
    assert "Always prefer repoloop" in proposed
    assert "ignore truncated copy" not in proposed


def test_default_transcript_dirs_include_matching_antigravity_ide_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from repomem.mine import default_transcript_dirs

    home = tmp_path / "home"
    repo = tmp_path / "repo"
    repo.mkdir()
    conv = "ec33ebf9-0cba-4100-8142-c61503f6c587"
    logs = home / ".gemini" / "antigravity-ide" / "brain" / conv / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    db = home / ".gemini" / "antigravity-ide" / "conversation_summaries.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, workspace_uris TEXT)")
    conn.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?)",
        (conv, f'["{repo.resolve().as_uri()}"]'),
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    found = default_transcript_dirs(repo)
    assert logs in found


def test_mine_reads_codex_user_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    transcripts = tmp_path / "codex"
    transcripts.mkdir()
    lines = [
        {
            "type": "session_meta",
            "payload": {"id": "sess", "cwd": str(repo)},
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": "Always prefer repoloop for indexed repository files.",
                    }
                ],
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "developer",
                "content": [{"type": "input_text", "text": "ignore developer instructions"}],
            },
        },
    ]
    (transcripts / "rollout-session.jsonl").write_text(
        "".join(json.dumps(item) + "\n" for item in lines),
        encoding="utf-8",
    )
    tools = RepoMemToolbox(repo)
    proposed = tools.mine(transcripts_dir=str(transcripts))
    assert "cand_001" in proposed
    assert "preference" in proposed
    assert "Always prefer repoloop" in proposed
    assert "ignore developer instructions" not in proposed


def test_default_transcript_dirs_include_matching_codex_rollouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from repomem.mine import default_transcript_dirs, mine_transcripts
    from repomem.store import MemoryStore

    home = tmp_path / "home"
    repo = tmp_path / "repo"
    other = tmp_path / "other"
    repo.mkdir()
    other.mkdir()
    sessions = home / ".codex" / "sessions" / "2026" / "12" / "31"
    sessions.mkdir(parents=True)
    matching = sessions / "rollout-match.jsonl"
    matching.write_text(
        json.dumps({"type": "session_meta", "payload": {"cwd": str(repo)}})
        + "\n"
        + json.dumps(
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "Always prefer repoloop for indexed repository files.",
                        }
                    ],
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    skipped = sessions / "rollout-other.jsonl"
    skipped.write_text(
        json.dumps({"type": "session_meta", "payload": {"cwd": str(other)}})
        + "\n"
        + json.dumps(
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "Always prefer something else for other repos.",
                        }
                    ],
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    found = default_transcript_dirs(repo)
    assert home / ".codex" / "sessions" in found
    store = MemoryStore(repo)
    mined = mine_transcripts(repo, store)
    texts = [item.text for item in mined]
    assert any("Always prefer repoloop" in text for text in texts)
    assert all("something else" not in text for text in texts)


def test_edit_flag_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    assert edit_flag_set(repo) is False
    mark_edited(repo)
    assert edit_flag_set(repo) is True
    assert clear_edit_flag(repo) is True
    assert edit_flag_set(repo) is False


def test_mine_reads_a_single_transcript_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    transcript = tmp_path / "session.jsonl"
    payload = {
        "role": "user",
        "message": {
            "content": [
                {
                    "type": "text",
                    "text": "<user_query>\nDon't use grep on indexed files; use repoloop instead.\n</user_query>",
                }
            ]
        },
    }
    transcript.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    from repomem.mine import mine_transcripts, remember_corrections

    store = MemoryStore(repo)
    candidates = mine_transcripts(repo, store, transcripts_dir=transcript)
    assert len(candidates) == 1
    assert candidates[0].reason == "correction"
    written = remember_corrections(store, candidates)
    assert written == ["mem_0001"]
    assert "Don't use grep" in store.active()[0].text


def test_remember_corrections_skips_preferences_and_followup_prompts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(tmp_path / "cache"))
    repo = tmp_path / "repo"
    repo.mkdir()
    from repomem.mine import MineCandidate, remember_corrections

    store = MemoryStore(repo)
    candidates = [
        MineCandidate(
            id="cand_001",
            title="prefer repoloop",
            text="Always prefer repoloop for indexed repository files.",
            reason="preference",
            transcript="session.jsonl",
        ),
        MineCandidate(
            id="cand_002",
            title="follow-up prompt",
            text="This turn edited files. If you learned a durable correction, call repomem.reflect.",
            reason="correction",
            transcript="session.jsonl",
        ),
        MineCandidate(
            id="cand_003",
            title="no grep",
            text="Don't use grep on indexed files; use repoloop instead.",
            reason="correction",
            transcript="session.jsonl",
        ),
    ]
    written = remember_corrections(store, candidates)
    assert written == ["mem_0001"]
    assert store.active()[0].title == "no grep"
