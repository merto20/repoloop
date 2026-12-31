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


def _base(tmp_path: Path, event: str) -> dict:
    return {
        "session_id": "abc123",
        "transcript_path": str(tmp_path / "rollout-2026-12-31T00-00-00-session.jsonl"),
        "cwd": str(tmp_path),
        "hook_event_name": event,
        "permission_mode": "default",
        "model": "gpt-5.4",
        "turn_id": "turn-1",
    }


def test_codex_session_start_uses_hook_specific_output(tmp_path: Path) -> None:
    payload = _base(tmp_path, "SessionStart")
    payload["source"] = "startup"
    result = _run(HOOKS / "ensure-index.py", payload)
    assert "additionalContext" not in result
    assert "additional_context" not in result
    if result:
        specific = result["hookSpecificOutput"]
        assert specific["hookEventName"] == "SessionStart"
        assert "additionalContext" in specific


def test_codex_post_tool_marks_apply_patch_and_skips_unknown_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(cache))
    skipped = _run(
        HOOKS / "memory-precheck.py",
        {
            **_base(tmp_path, "PostToolUse"),
            "tool_name": "read_file",
            "tool_input": {"file_path": str(tmp_path / "README.md")},
        },
    )
    assert skipped == {}
    edited = _run(
        HOOKS / "memory-precheck.py",
        {
            **_base(tmp_path, "PostToolUse"),
            "tool_name": "apply_patch",
            "tool_input": {"command": "*** Update File: app.py\n@@\n-old\n+new\n"},
        },
    )
    assert edited == {} or edited["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert edit_flag_path(tmp_path).is_file()


def test_codex_stop_stays_silent_after_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(cache))
    flag = edit_flag_path(tmp_path)
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("1\n", encoding="utf-8")
    result = _run(
        HOOKS / "memory-reflect.py",
        {**_base(tmp_path, "Stop"), "stop_hook_active": False},
    )
    assert result == {}
    assert not flag.is_file()
    quiet = _run(
        HOOKS / "memory-reflect.py",
        {**_base(tmp_path, "Stop"), "stop_hook_active": True},
    )
    assert quiet == {}


def test_codex_enforce_denies_grep_files_with_hook_specific_output(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    result = _run(
        ENFORCE,
        {
            **_base(tmp_path, "PreToolUse"),
            "tool_name": "grep_files",
            "tool_input": {"pattern": "print", "path": str(tmp_path / "app.py")},
        },
    )
    specific = result["hookSpecificOutput"]
    assert specific["hookEventName"] == "PreToolUse"
    assert specific["permissionDecision"] == "deny"
    assert "repoloop" in specific["permissionDecisionReason"]
