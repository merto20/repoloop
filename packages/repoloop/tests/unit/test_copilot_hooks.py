from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from repomem.session import edit_flag_path

HOOKS = Path(__file__).resolve().parents[2] / "src" / "repoloop" / "hook_scripts"


def _run(script: str, payload: dict) -> dict:
    proc = subprocess.run(
        [sys.executable, str(HOOKS / script)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout or "{}")


def test_copilot_session_start_uses_additional_context(tmp_path: Path) -> None:
    payload = {
        "sessionId": "s1",
        "cwd": str(tmp_path),
        "source": "new",
    }
    result = _run("ensure-index.py", payload)
    assert "additional_context" not in result
    assert "additionalContext" in result or result == {}


def test_copilot_post_tool_marks_edit_and_skips_unknown_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(cache))
    skipped = _run(
        "memory-precheck.py",
        {"toolName": "view", "toolArgs": {"path": "README.md"}, "cwd": str(tmp_path)},
    )
    assert skipped == {}
    edited = _run(
        "memory-precheck.py",
        {
            "toolName": "edit",
            "toolArgs": {"path": str(tmp_path / "app.py")},
            "cwd": str(tmp_path),
        },
    )
    assert "additionalContext" in edited or edited == {}
    assert edit_flag_path(tmp_path).is_file()


def test_copilot_agent_stop_stays_silent_after_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    monkeypatch.setenv("REPOMEM_CACHE_DIR", str(cache))
    flag = edit_flag_path(tmp_path)
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("1\n", encoding="utf-8")
    result = _run(
        "memory-reflect.py",
        {
            "cwd": str(tmp_path),
            "stopReason": "end_turn",
            "stop_hook_active": False,
        },
    )
    assert result == {}
    assert not flag.is_file()
    quiet = _run(
        "memory-reflect.py",
        {
            "cwd": str(tmp_path),
            "stopReason": "end_turn",
            "stop_hook_active": True,
        },
    )
    assert quiet == {}
