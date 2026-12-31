from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from repomem.session import edit_flag_path

HOOKS = Path(__file__).resolve().parents[2] / "src" / "repoloop" / "hook_scripts"
ENFORCE = Path(__file__).resolve().parents[4] / ".github" / "hooks" / "enforce-repoloop.py"


def _run(script: Path, payload: dict) -> dict:
    proc = subprocess.run(
        [sys.executable, str(script)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout or "{}")


def test_claude_session_start_uses_hook_specific_output(tmp_path: Path) -> None:
    payload = {
        "session_id": "abc123",
        "transcript_path": str(tmp_path / "session.jsonl"),
        "cwd": str(tmp_path),
        "hook_event_name": "SessionStart",
        "source": "startup",
    }
    result = _run(HOOKS / "ensure-index.py", payload)
    assert "additionalContext" not in result
    assert "additional_context" not in result
    if result:
        specific = result["hookSpecificOutput"]
        assert specific["hookEventName"] == "SessionStart"
        assert "additionalContext" in specific


def test_claude_post_tool_marks_edit_and_skips_unknown_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(cache))
    skipped = _run(
        HOOKS / "memory-precheck.py",
        {
            "session_id": "abc123",
            "transcript_path": str(tmp_path / "session.jsonl"),
            "cwd": str(tmp_path),
            "hook_event_name": "PostToolUse",
            "tool_name": "Read",
            "tool_input": {"file_path": str(tmp_path / "README.md")},
        },
    )
    assert skipped == {}
    edited = _run(
        HOOKS / "memory-precheck.py",
        {
            "session_id": "abc123",
            "transcript_path": str(tmp_path / "session.jsonl"),
            "cwd": str(tmp_path),
            "hook_event_name": "PostToolUse",
            "permission_mode": "default",
            "tool_name": "Edit",
            "tool_input": {"file_path": str(tmp_path / "app.py")},
        },
    )
    assert edited == {} or edited["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert edit_flag_path(tmp_path).is_file()


def test_claude_stop_stays_silent_after_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(cache))
    flag = edit_flag_path(tmp_path)
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("1\n", encoding="utf-8")
    result = _run(
        HOOKS / "memory-reflect.py",
        {
            "session_id": "abc123",
            "transcript_path": str(tmp_path / "session.jsonl"),
            "cwd": str(tmp_path),
            "hook_event_name": "Stop",
            "stop_hook_active": False,
        },
    )
    assert result == {}
    assert not flag.is_file()
    quiet = _run(
        HOOKS / "memory-reflect.py",
        {
            "session_id": "abc123",
            "transcript_path": str(tmp_path / "session.jsonl"),
            "cwd": str(tmp_path),
            "hook_event_name": "Stop",
            "stop_hook_active": True,
        },
    )
    assert quiet == {}


def test_claude_stop_mines_transcript_corrections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(cache))
    transcript = tmp_path / "session.jsonl"
    payload = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": "Don't use grep on indexed files; use repoloop instead.",
                }
            ],
        },
    }
    transcript.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    result = _run(
        HOOKS / "memory-reflect.py",
        {
            "session_id": "abc123",
            "transcript_path": str(transcript),
            "cwd": str(tmp_path),
            "hook_event_name": "Stop",
            "stop_hook_active": False,
        },
    )
    assert result == {}
    events = (tmp_path / ".repomem" / "events.jsonl").read_text(encoding="utf-8")
    assert "Don't use grep" in events
    assert "mine" in events


def test_claude_enforce_denies_grep_with_hook_specific_output(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    result = _run(
        ENFORCE,
        {
            "session_id": "abc123",
            "transcript_path": str(tmp_path / "session.jsonl"),
            "cwd": str(tmp_path),
            "permission_mode": "default",
            "hook_event_name": "PreToolUse",
            "tool_name": "Grep",
            "tool_input": {"pattern": "print", "path": str(tmp_path / "app.py")},
        },
    )
    specific = result["hookSpecificOutput"]
    assert specific["hookEventName"] == "PreToolUse"
    assert specific["permissionDecision"] == "deny"
    assert "repoloop" in specific["permissionDecisionReason"]
