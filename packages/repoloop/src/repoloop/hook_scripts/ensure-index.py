#!/usr/bin/env python3
"""Refresh the local repoloop database at session start and inject the memory catalog."""

from __future__ import annotations

import contextlib
import json
import shutil
import subprocess
import sys
from pathlib import Path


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
    event = str(payload.get("hook_event_name") or "")
    if event in {"SessionStart", "PreToolUse", "PostToolUse", "Stop"} and "session_id" in payload:
        return "claude"
    source = payload.get("source")
    if source in {"startup", "resume", "new"} and (
        "sessionId" in payload or "session_id" in payload
    ):
        return "copilot"
    if event in {"sessionStart", "SessionStart"}:
        return "copilot"
    return "cursor"


def _ok(additional_context: str | None = None, *, harness: str = "cursor") -> int:
    if not additional_context:
        print(json.dumps({}))
        return 0
    if harness == "antigravity":
        print(
            json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": additional_context}}]})
        )
        return 0
    if harness in {"claude", "codex"}:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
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


def _ensure_command(repo_root: Path) -> list[str] | None:
    if shutil.which("uv"):
        return [
            "uv",
            "run",
            "--directory",
            str(repo_root),
            "--package",
            "repoloop",
            "--extra",
            "fastembed",
            "repoloop",
            "ensure",
            "--repo",
            str(repo_root),
        ]
    if shutil.which("repoloop"):
        return ["repoloop", "ensure", "--repo", str(repo_root)]
    return None


def _catalog_command(repo_root: Path) -> list[str] | None:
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
            "catalog",
            "--max-tokens",
            "400",
        ]
    if shutil.which("repomem"):
        return ["repomem", "--repo", str(repo_root), "catalog", "--max-tokens", "400"]
    return None


def _payload(raw: str) -> dict:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _repo_root(payload: dict) -> Path:
    repo_root = Path.cwd()
    raw = payload.get("cwd") or payload.get("workspace_root")
    if not raw:
        paths = payload.get("workspacePaths")
        if isinstance(paths, list) and paths:
            raw = paths[0]
    return Path(raw or repo_root).resolve()


def main() -> int:
    raw = sys.stdin.read().strip()
    payload = _payload(raw)
    harness = _harness(payload)
    repo_root = _repo_root(payload)

    command = _ensure_command(repo_root)
    if command is not None:
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                command,
                cwd=repo_root,
                check=False,
                stdout=sys.stderr,
                stderr=sys.stderr,
                timeout=120,
            )

    catalog = _catalog_command(repo_root)
    context = None
    if catalog is not None:
        try:
            proc = subprocess.run(
                catalog,
                cwd=repo_root,
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            body = (proc.stdout or "").strip()
            if proc.returncode == 0 and body:
                context = "Active repomem catalog — recall or precheck before editing:\n" + body
        except (OSError, subprocess.TimeoutExpired):
            context = None
    return _ok(context, harness=harness)


if __name__ == "__main__":
    raise SystemExit(main())
