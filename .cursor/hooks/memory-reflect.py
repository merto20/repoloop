#!/usr/bin/env python3
"""Mine transcript corrections after a completed turn. Never start a follow-up."""

from __future__ import annotations

import json
import os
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
    if payload.get("hook_event_name") == "Stop" and "session_id" in payload:
        return "claude"
    if payload.get("hook_event_name") in {"Stop", "agentStop"}:
        return "copilot"
    if "stop_hook_active" in payload or "stopReason" in payload or "stop_reason" in payload:
        return "copilot"
    return "cursor"


def _emit() -> int:
    print(json.dumps({}))
    return 0


def _flag_path(repo_root: Path) -> Path:
    src = repo_root / "packages" / "repomem" / "src"
    if src.is_dir():
        sys.path.insert(0, str(src))
    try:
        from repomem.session import edit_flag_path

        return edit_flag_path(repo_root)
    except ImportError:
        return repo_root / ".repomem" / "edit.flag"


def _consume_flag(repo_root: Path) -> bool:
    src = repo_root / "packages" / "repomem" / "src"
    if src.is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))
    try:
        from repomem.session import clear_edit_flag, edit_flag_set

        if not edit_flag_set(repo_root):
            return False
        clear_edit_flag(repo_root)
        return True
    except ImportError:
        path = _flag_path(repo_root)
        if not path.is_file():
            return False
        path.unlink()
        return True


def _should_capture(payload: dict, *, harness: str) -> bool:
    if harness == "antigravity":
        if payload.get("continuationActive") is True:
            return False
        if payload.get("fullyIdle") is False:
            return False
        reason = str(payload.get("terminationReason") or "NO_TOOL_CALL")
        return reason in {"", "NO_TOOL_CALL"}
    if harness in {"claude", "copilot", "codex"}:
        active = payload.get("stop_hook_active")
        if active is True:
            return False
        reason = str(payload.get("stopReason") or payload.get("stop_reason") or "end_turn")
        return reason in {"", "end_turn"}
    status = str(payload.get("status") or "")
    loop_count = payload.get("loop_count", 0)
    try:
        loop_count = int(loop_count)
    except (TypeError, ValueError):
        loop_count = 0
    return status == "completed" and loop_count == 0


def _transcript_path(payload: dict) -> Path | None:
    raw = payload.get("transcript_path") or payload.get("transcriptPath")
    if not raw:
        return None
    path = Path(str(raw)).expanduser()
    return path if path.is_file() else None


def _mine_corrections(repo_root: Path, payload: dict) -> None:
    path = _transcript_path(payload)
    if path is None:
        return
    src = repo_root / "packages" / "repomem" / "src"
    if src.is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))
    try:
        from repomem.mine import mine_transcripts, remember_corrections
        from repomem.store import MemoryStore
    except ImportError:
        return
    try:
        store = MemoryStore(repo_root)
        candidates = mine_transcripts(repo_root, store, transcripts_dir=path)
        remember_corrections(store, candidates)
    except (OSError, ValueError, TypeError):
        return


def main() -> int:
    raw = sys.stdin.read().strip()
    payload: dict = {}
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return _emit()
        if isinstance(parsed, dict):
            payload = parsed

    harness = _harness(payload)
    if not _should_capture(payload, harness=harness):
        return _emit()

    raw_root = payload.get("cwd") or payload.get("workspace_root")
    if not raw_root:
        paths = payload.get("workspacePaths")
        if isinstance(paths, list) and paths:
            raw_root = paths[0]
    repo_root = Path(raw_root or os.getcwd()).resolve()
    _consume_flag(repo_root)
    _mine_corrections(repo_root, payload)
    return _emit()


if __name__ == "__main__":
    raise SystemExit(main())
