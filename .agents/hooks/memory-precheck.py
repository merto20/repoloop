#!/usr/bin/env python3
"""After an edit, inject path precheck hits and mark the session edited."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

EDIT_TOOLS = {
    "StrReplace",
    "Write",
    "Edit",
    "edit",
    "create",
    "apply_patch",
    "str_replace_editor",
    "write_file",
    "edit_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
}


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
    if "toolName" in payload or "toolArgs" in payload:
        return "copilot"
    if payload.get("hook_event_name") in {"PostToolUse", "postToolUse"}:
        return "copilot"
    return "cursor"


def _emit(
    additional_context: str | None = None,
    *,
    harness: str = "cursor",
    result: str | None = None,
) -> int:
    if not additional_context:
        print(json.dumps({}))
        return 0
    if harness == "antigravity":
        prefix = f"{result}\n\n" if result else ""
        print(json.dumps({"overwriteResult": prefix + additional_context}))
        return 0
    if harness in {"claude", "codex"}:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PostToolUse",
                        "additionalContext": additional_context,
                    }
                }
            )
        )
        return 0
    if harness == "copilot":
        print(json.dumps({"additionalContext": additional_context}))
        return 0
    print(json.dumps({"additional_context": additional_context}))
    return 0


def _tool_input(payload: dict) -> dict:
    tool_call = payload.get("toolCall")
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
    return tool_input if isinstance(tool_input, dict) else {}


def _edited_path(tool_input: dict) -> str | None:
    for key in ("path", "file_path", "target_file", "relative_path", "filePath", "Path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    command = tool_input.get("command")
    if isinstance(command, str):
        for line in command.splitlines():
            stripped = line.strip()
            for prefix in ("*** Update File: ", "*** Add File: ", "*** Delete File: "):
                if stripped.startswith(prefix):
                    path = stripped[len(prefix) :].strip()
                    if path:
                        return path
    return None


def _rel_path(raw_path: str, repo_root: Path) -> str | None:
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = repo_root / candidate
    try:
        return candidate.resolve().relative_to(repo_root).as_posix()
    except (OSError, ValueError):
        return None


def _repomem_base(repo_root: Path) -> list[str] | None:
    if shutil.which("uv"):
        return [
            "uv",
            "run",
            "--directory",
            str(repo_root),
            "--package",
            "repomem",
            "repomem",
            "--repo",
            str(repo_root),
        ]
    if shutil.which("repomem"):
        return ["repomem", "--repo", str(repo_root)]
    return None


def _mark_edited(repo_root: Path) -> None:
    src = repo_root / "packages" / "repomem" / "src"
    if src.is_dir():
        sys.path.insert(0, str(src))
    try:
        from repomem.session import mark_edited
    except ImportError:
        cache = repo_root / ".repomem"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "edit.flag").write_text("1\n", encoding="utf-8")
        return
    mark_edited(repo_root)


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        return _emit()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return _emit()
    if not isinstance(payload, dict):
        return _emit()

    harness = _harness(payload)
    raw_root = payload.get("cwd") or payload.get("workspace_root")
    if not raw_root:
        paths = payload.get("workspacePaths")
        if isinstance(paths, list) and paths:
            raw_root = paths[0]
    repo_root = Path(raw_root or os.getcwd()).resolve()
    tool_call = payload.get("toolCall")
    tool = str(
        (tool_call.get("name") if isinstance(tool_call, dict) else None)
        or payload.get("toolName")
        or payload.get("tool_name")
        or payload.get("tool")
        or ""
    )
    if tool not in EDIT_TOOLS:
        return _emit(harness=harness)

    _mark_edited(repo_root)
    raw_path = _edited_path(_tool_input(payload))
    rel = _rel_path(raw_path, repo_root) if raw_path else None
    command = _repomem_base(repo_root)
    if command is None or not rel:
        return _emit(harness=harness)

    try:
        proc = subprocess.run(
            [*command, "precheck", "--path", rel],
            cwd=repo_root,
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return _emit(harness=harness)

    body = (proc.stdout or "").strip()
    if proc.returncode != 0 or not body or body == "No active gotchas.":
        return _emit(harness=harness)
    result = payload.get("result")
    return _emit(
        f"repomem precheck for `{rel}`:\n{body}",
        harness=harness,
        result=result if isinstance(result, str) else None,
    )


if __name__ == "__main__":
    raise SystemExit(main())
