"""Install memory-loop hooks for Cursor, Copilot, Claude Code, Antigravity, and Codex without clobbering enforcement hooks."""

from __future__ import annotations

import json
import stat
from pathlib import Path

HOOK_SCRIPTS = ("ensure-index.py", "memory-precheck.py", "memory-reflect.py")

SESSION_START = {
    "command": ".cursor/hooks/ensure-index.py",
    "timeout": 120,
    "failClosed": False,
}
POST_TOOL_USE = {
    "command": ".cursor/hooks/memory-precheck.py",
    "matcher": "StrReplace|Write",
    "timeout": 20,
    "failClosed": False,
}
STOP_HOOK = {
    "command": ".cursor/hooks/memory-reflect.py",
    "timeout": 5,
    "failClosed": False,
    "loop_limit": 1,
}

COPILOT_SESSION_START = {
    "type": "command",
    "command": "python3 .github/hooks/ensure-index.py",
    "timeoutSec": 120,
}
COPILOT_POST_TOOL_USE = {
    "type": "command",
    "command": "python3 .github/hooks/memory-precheck.py",
    "timeoutSec": 20,
}
COPILOT_AGENT_STOP = {
    "type": "command",
    "command": "python3 .github/hooks/memory-reflect.py",
    "timeoutSec": 5,
}

CLAUDE_SESSION_START = "python3 .claude/hooks/ensure-index.py"
CLAUDE_POST_TOOL_USE = "python3 .claude/hooks/memory-precheck.py"
CLAUDE_STOP = "python3 .claude/hooks/memory-reflect.py"

ANTIGRAVITY_SESSION_START = "python3 ./hooks/ensure-index.py"
ANTIGRAVITY_POST_TOOL_USE = "python3 ./hooks/memory-precheck.py"
ANTIGRAVITY_STOP = "python3 ./hooks/memory-reflect.py"

CODEX_SESSION_START = 'python3 "$(git rev-parse --show-toplevel)/.codex/hooks/ensure-index.py"'
CODEX_POST_TOOL_USE = 'python3 "$(git rev-parse --show-toplevel)/.codex/hooks/memory-precheck.py"'
CODEX_STOP = 'python3 "$(git rev-parse --show-toplevel)/.codex/hooks/memory-reflect.py"'


def install_memory_hooks(repo_root: Path) -> tuple[list[str], list[str]]:
    wrote: list[str] = []
    kept: list[str] = []
    source_dir = Path(__file__).resolve().parent / "hook_scripts"
    _install_script_set(
        repo_root,
        source_dir,
        repo_root / ".cursor" / "hooks",
        wrote,
        kept,
    )
    _install_cursor_config(repo_root, wrote, kept)
    _install_script_set(
        repo_root,
        source_dir,
        repo_root / ".github" / "hooks",
        wrote,
        kept,
    )
    _install_copilot_config(repo_root, wrote, kept)
    _install_script_set(
        repo_root,
        source_dir,
        repo_root / ".claude" / "hooks",
        wrote,
        kept,
    )
    _install_claude_config(repo_root, wrote, kept)
    _install_script_set(
        repo_root,
        source_dir,
        repo_root / ".agents" / "hooks",
        wrote,
        kept,
    )
    _install_antigravity_config(repo_root, wrote, kept)
    _install_script_set(
        repo_root,
        source_dir,
        repo_root / ".codex" / "hooks",
        wrote,
        kept,
    )
    _install_codex_config(repo_root, wrote, kept)
    return wrote, kept


def _install_script_set(
    repo_root: Path,
    source_dir: Path,
    hooks_dir: Path,
    wrote: list[str],
    kept: list[str],
) -> None:
    hooks_dir.mkdir(parents=True, exist_ok=True)
    for name in HOOK_SCRIPTS:
        dest = hooks_dir / name
        rel = dest.relative_to(repo_root).as_posix()
        src = source_dir / name
        if dest.exists():
            kept.append(rel)
            _ensure_executable(dest)
            continue
        dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        _ensure_executable(dest)
        wrote.append(rel)


def _install_cursor_config(repo_root: Path, wrote: list[str], kept: list[str]) -> None:
    hooks_path = repo_root / ".cursor" / "hooks.json"
    rel_hooks = ".cursor/hooks.json"
    payload = _load_hooks(hooks_path)
    changed = _merge_hook(payload, "sessionStart", SESSION_START)
    changed = _merge_hook(payload, "postToolUse", POST_TOOL_USE) or changed
    changed = _merge_hook(payload, "stop", STOP_HOOK) or changed
    _write_hooks_config(hooks_path, rel_hooks, payload, changed, wrote, kept)


def _install_copilot_config(repo_root: Path, wrote: list[str], kept: list[str]) -> None:
    hooks_path = repo_root / ".github" / "hooks" / "repoloop.json"
    rel_hooks = ".github/hooks/repoloop.json"
    payload = _load_hooks(hooks_path)
    changed = _merge_hook(payload, "sessionStart", COPILOT_SESSION_START)
    changed = _merge_hook(payload, "postToolUse", COPILOT_POST_TOOL_USE) or changed
    changed = _merge_hook(payload, "agentStop", COPILOT_AGENT_STOP) or changed
    _write_hooks_config(hooks_path, rel_hooks, payload, changed, wrote, kept)


def _install_claude_config(repo_root: Path, wrote: list[str], kept: list[str]) -> None:
    hooks_path = repo_root / ".claude" / "settings.json"
    rel_hooks = ".claude/settings.json"
    payload = _load_claude_settings(hooks_path)
    changed = _merge_claude_hook(payload, "SessionStart", None, CLAUDE_SESSION_START)
    changed = (
        _merge_claude_hook(payload, "PostToolUse", "Edit|Write", CLAUDE_POST_TOOL_USE) or changed
    )
    changed = _merge_claude_hook(payload, "Stop", None, CLAUDE_STOP) or changed
    _write_hooks_config(hooks_path, rel_hooks, payload, changed, wrote, kept)


def _install_codex_config(repo_root: Path, wrote: list[str], kept: list[str]) -> None:
    hooks_path = repo_root / ".codex" / "hooks.json"
    rel_hooks = ".codex/hooks.json"
    payload = _load_claude_settings(hooks_path)
    changed = _merge_claude_hook(payload, "SessionStart", None, CODEX_SESSION_START)
    changed = (
        _merge_claude_hook(payload, "PostToolUse", "apply_patch|Edit|Write", CODEX_POST_TOOL_USE)
        or changed
    )
    changed = _merge_claude_hook(payload, "Stop", None, CODEX_STOP) or changed
    _write_hooks_config(hooks_path, rel_hooks, payload, changed, wrote, kept)


def _install_antigravity_config(repo_root: Path, wrote: list[str], kept: list[str]) -> None:
    hooks_path = repo_root / ".agents" / "hooks.json"
    rel_hooks = ".agents/hooks.json"
    payload = _load_antigravity_hooks(hooks_path)
    changed = _merge_antigravity_handler(
        payload,
        "repoloop-session",
        "SessionStart",
        None,
        ANTIGRAVITY_SESSION_START,
        120,
    )
    changed = (
        _merge_antigravity_handler(
            payload,
            "repoloop-precheck",
            "PostToolUse",
            "write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content",
            ANTIGRAVITY_POST_TOOL_USE,
            20,
        )
        or changed
    )
    changed = (
        _merge_antigravity_handler(
            payload,
            "repoloop-reflect",
            "Stop",
            None,
            ANTIGRAVITY_STOP,
            5,
        )
        or changed
    )
    _write_hooks_config(hooks_path, rel_hooks, payload, changed, wrote, kept)


def _write_hooks_config(
    hooks_path: Path,
    rel_hooks: str,
    payload: dict[str, object],
    changed: bool,
    wrote: list[str],
    kept: list[str],
) -> None:
    if hooks_path.exists() and not changed:
        kept.append(rel_hooks)
        return
    hooks_path.parent.mkdir(parents=True, exist_ok=True)
    hooks_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    wrote.append(rel_hooks)


def _load_hooks(path: Path) -> dict[str, object]:
    if not path.is_file():
        return {"version": 1, "hooks": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"version": 1, "hooks": {}}
    if not isinstance(payload, dict):
        return {"version": 1, "hooks": {}}
    payload.setdefault("version", 1)
    hooks = payload.get("hooks")
    if not isinstance(hooks, dict):
        payload["hooks"] = {}
    return payload


def _load_claude_settings(path: Path) -> dict[str, object]:
    if not path.is_file():
        return {"hooks": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"hooks": {}}
    if not isinstance(payload, dict):
        return {"hooks": {}}
    hooks = payload.get("hooks")
    if not isinstance(hooks, dict):
        payload["hooks"] = {}
    return payload


def _merge_claude_hook(
    payload: dict[str, object],
    event: str,
    matcher: str | None,
    command: str,
) -> bool:
    hooks = payload.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        payload["hooks"] = {}
        hooks = payload["hooks"]
    current = hooks.get(event)
    if not isinstance(current, list):
        current = []
        hooks[event] = current
    for group in current:
        if not isinstance(group, dict):
            continue
        nested = group.get("hooks")
        if not isinstance(nested, list):
            continue
        for item in nested:
            if isinstance(item, dict) and item.get("command") == command:
                return False
    entry: dict[str, object] = {"hooks": [{"type": "command", "command": command}]}
    if matcher:
        entry["matcher"] = matcher
    current.append(entry)
    return True


def _load_antigravity_hooks(path: Path) -> dict[str, object]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _merge_antigravity_handler(
    payload: dict[str, object],
    name: str,
    event: str,
    matcher: str | None,
    command: str,
    timeout: int,
) -> bool:
    current = payload.get(name)
    if isinstance(current, dict):
        handlers = current.get(event)
        if isinstance(handlers, list):
            for item in handlers:
                if isinstance(item, dict) and item.get("command") == command:
                    return False
                nested = item.get("hooks") if isinstance(item, dict) else None
                if isinstance(nested, list):
                    for hook in nested:
                        if isinstance(hook, dict) and hook.get("command") == command:
                            return False
    entry: dict[str, object] = {"type": "command", "command": command, "timeout": timeout}
    if matcher:
        payload[name] = {event: [{"matcher": matcher, "hooks": [entry]}]}
    else:
        payload[name] = {event: [entry]}
    return True


def _merge_hook(payload: dict[str, object], event: str, entry: dict[str, object]) -> bool:
    hooks = payload.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        payload["hooks"] = {}
        hooks = payload["hooks"]
    current = hooks.get(event)
    if not isinstance(current, list):
        current = []
        hooks[event] = current
    command = entry["command"]
    for item in current:
        if isinstance(item, dict) and item.get("command") == command:
            return False
    current.append(dict(entry))
    return True


def _ensure_executable(path: Path) -> None:
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
