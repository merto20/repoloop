"""preToolUse helper that rewrites verbose Shell commands through shellslim."""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path

from shellslim.classifier import should_wrap


def rewrite_command(command: str, repo_root: Path) -> str | None:
    stripped = command.strip()
    if not stripped or not should_wrap(stripped):
        return None
    runner = _runner(repo_root)
    return f"{runner} --shell -- {shlex.quote(stripped)}"


def _runner(repo_root: Path) -> str:
    local = repo_root / ".venv" / "bin" / "shellslim"
    if local.is_file():
        return shlex.quote(str(local))
    return "uv run --package repoloop-shell shellslim"


SHELL_TOOLS = {"Shell", "shell", "bash", "powershell", "Bash", "PowerShell", "run_command"}


def _harness(payload: dict) -> str:
    if "conversationId" in payload or "transcriptPath" in payload or "hookEventName" in payload:
        return "antigravity"
    if "turn_id" in payload or "model" in payload:
        return "codex"
    transcript = str(payload.get("transcript_path") or "").replace("\\", "/")
    if "/.codex/" in transcript or Path(transcript).name.startswith("rollout-"):
        return "codex"
    if "transcript_path" in payload or "permission_mode" in payload:
        return "claude"
    if payload.get("hook_event_name") == "PreToolUse" and "session_id" in payload:
        return "claude"
    if payload.get("hook_event_name") in {"PreToolUse", "preToolUse"}:
        return "copilot"
    if "toolName" in payload or "toolArgs" in payload:
        return "copilot"
    return "cursor"


def _allow(*, harness: str, updated: dict | None = None) -> int:
    if harness == "cursor":
        payload: dict = {"permission": "allow"}
        if updated is not None:
            payload["updated_input"] = updated
        print(json.dumps(payload))
        return 0
    if updated is None:
        print(json.dumps({}))
        return 0
    if harness == "antigravity":
        overwrite = {"CommandLine": updated.get("CommandLine") or updated.get("command")}
        print(json.dumps({"overwrite": overwrite}))
        return 0
    if harness in {"claude", "codex"}:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "allow",
                        "updatedInput": updated,
                    }
                }
            )
        )
        return 0
    print(
        json.dumps(
            {
                "permissionDecision": "allow",
                "modifiedArgs": updated,
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "updatedInput": updated,
                },
            }
        )
    )
    return 0


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        return _allow(harness="cursor")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return _allow(harness="cursor")
    if not isinstance(payload, dict):
        return _allow(harness="cursor")

    harness = _harness(payload)
    tool_call = payload.get("toolCall")
    tool = str(
        (tool_call.get("name") if isinstance(tool_call, dict) else None)
        or payload.get("toolName")
        or payload.get("tool_name")
        or payload.get("tool")
        or ""
    )
    tool_input = (
        (tool_call.get("args") if isinstance(tool_call, dict) else None)
        or payload.get("toolArgs")
        or payload.get("tool_input")
        or payload.get("input")
        or payload.get("arguments")
        or {}
    )
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except json.JSONDecodeError:
            tool_input = {}
    if not isinstance(tool_input, dict):
        tool_input = {}

    if tool not in SHELL_TOOLS:
        return _allow(harness=harness)

    command = str(tool_input.get("CommandLine") or tool_input.get("command") or "")
    cwd = payload.get("cwd") or payload.get("workspace_root")
    if not cwd:
        paths = payload.get("workspacePaths")
        if isinstance(paths, list) and paths:
            cwd = paths[0]
    rewritten = rewrite_command(command, Path(cwd or os.getcwd()).resolve())
    if not rewritten:
        return _allow(harness=harness)

    updated = dict(tool_input)
    if "CommandLine" in tool_input or harness == "antigravity":
        updated["CommandLine"] = rewritten
    else:
        updated["command"] = rewritten
    return _allow(harness=harness, updated=updated)


if __name__ == "__main__":
    raise SystemExit(main())
