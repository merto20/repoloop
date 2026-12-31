#!/usr/bin/env python3
"""Rewrite verbose Shell commands through shellslim when the package is available."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _harness(payload: dict) -> str:
    if "conversationId" in payload or "transcriptPath" in payload or "hookEventName" in payload:
        return "antigravity"
    if "transcript_path" in payload or "permission_mode" in payload:
        return "claude"
    if payload.get("hook_event_name") in {"PreToolUse", "preToolUse"}:
        return "copilot"
    return "cursor"


def _allow(updated: dict | None = None, *, harness: str = "cursor") -> int:
    if harness in {"claude", "copilot", "antigravity"}:
        print(json.dumps({}))
        return 0
    payload: dict = {"permission": "allow"}
    if updated is not None:
        payload["updated_input"] = updated
    print(json.dumps(payload))
    return 0


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        return _allow()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return _allow()
    if not isinstance(payload, dict):
        return _allow()

    harness = _harness(payload)
    cwd = payload.get("cwd") or payload.get("workspace_root")
    if not cwd:
        paths = payload.get("workspacePaths")
        if isinstance(paths, list) and paths:
            cwd = paths[0]
    repo_root = Path(cwd or os.getcwd()).resolve()
    src = repo_root / "packages" / "shellslim" / "src"
    core = repo_root / "packages" / "core" / "src"
    for path in (src, core):
        if path.is_dir():
            sys.path.insert(0, str(path))

    try:
        from shellslim.hook import main as hook_main
    except ImportError:
        return _allow(harness=harness)
    return hook_main_with_payload(hook_main, raw)


def hook_main_with_payload(hook_main, raw: str) -> int:
    sys.stdin = _Stdin(raw)
    return hook_main()


class _Stdin:
    def __init__(self, raw: str) -> None:
        self._raw = raw

    def read(self) -> str:
        return self._raw


if __name__ == "__main__":
    raise SystemExit(main())
