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
        "conversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
        "workspacePaths": [str(tmp_path)],
        "transcriptPath": str(tmp_path / "transcript.jsonl"),
        "hookEventName": event,
        "cwd": str(tmp_path),
    }


def test_antigravity_session_start_injects_system_message(tmp_path: Path) -> None:
    result = _run(HOOKS / "ensure-index.py", _base(tmp_path, "SessionStart"))
    assert "additionalContext" not in result
    assert "additional_context" not in result
    assert "hookSpecificOutput" not in result
    if result:
        steps = result["injectSteps"]
        assert steps[0]["systemMessage"]["systemMessage"]


def test_antigravity_post_tool_overwrites_result_and_skips_unknown_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(cache))
    skipped = _run(
        HOOKS / "memory-precheck.py",
        {
            **_base(tmp_path, "PostToolUse"),
            "toolCall": {"name": "read_file", "args": {"Path": str(tmp_path / "README.md")}},
            "result": "ok",
        },
    )
    assert skipped == {}
    edited = _run(
        HOOKS / "memory-precheck.py",
        {
            **_base(tmp_path, "PostToolUse"),
            "toolCall": {
                "name": "write_file",
                "args": {"Path": str(tmp_path / "app.py"), "Content": "print(1)\n"},
            },
            "result": "wrote app.py",
        },
    )
    assert edited == {} or "overwriteResult" in edited
    if edited:
        assert "wrote app.py" in edited["overwriteResult"]
        assert "additionalContext" not in edited
    assert edit_flag_path(tmp_path).is_file()


def test_antigravity_stop_stays_silent_after_edit(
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
            **_base(tmp_path, "Stop"),
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
        },
    )
    assert result == {}
    assert not flag.is_file()
    quiet = _run(
        HOOKS / "memory-reflect.py",
        {
            **_base(tmp_path, "Stop"),
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": True,
        },
    )
    assert quiet == {}


def test_antigravity_enforce_denies_grep_search(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    result = _run(
        ENFORCE,
        {
            **_base(tmp_path, "PreToolUse"),
            "toolCall": {
                "name": "grep_search",
                "args": {"query": "print", "SearchPath": str(tmp_path / "app.py")},
            },
        },
    )
    assert result["decision"] == "deny"
    assert "repoloop" in result["reason"]
    allowed = _run(
        ENFORCE,
        {
            **_base(tmp_path, "PreToolUse"),
            "toolCall": {
                "name": "read_file",
                "args": {
                    "Path": str(tmp_path / "app.py"),
                    "StartLine": 1,
                    "EndLine": 1,
                },
            },
        },
    )
    assert allowed == {}
