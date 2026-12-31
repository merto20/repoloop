#!/usr/bin/env python3
"""preToolUse hook that enforces repoloop MCP usage on every turn."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

CODE_EXTENSIONS = frozenset(
    {
        ".py",
        ".pyi",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".c",
        ".cc",
        ".cpp",
        ".h",
        ".hpp",
        ".cs",
        ".rb",
        ".php",
        ".swift",
        ".scala",
    }
)

EXEMPT_DIRS = (".cursor/", ".vscode/", ".github/", ".git/", ".claude/", ".agents/", ".codex/")
MAX_NARROW_READ_LINES = 80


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


def _allow(*, harness: str = "cursor") -> int:
    if harness in {"claude", "copilot", "antigravity", "codex"}:
        print(json.dumps({}))
        return 0
    print(json.dumps({"permission": "allow"}))
    return 0


def _deny(user_message: str, agent_message: str, *, harness: str = "cursor") -> int:
    reason = agent_message or user_message
    if harness == "antigravity":
        print(json.dumps({"decision": "deny", "reason": reason}))
        return 0
    if harness in {"claude", "codex"}:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": reason,
                    }
                }
            )
        )
        return 0
    if harness == "copilot":
        print(
            json.dumps(
                {
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            )
        )
        return 0
    print(
        json.dumps(
            {
                "permission": "deny",
                "user_message": user_message,
                "agent_message": agent_message,
            }
        )
    )
    return 0


def _rel_to_repo(raw_path: str | None, repo_root: Path) -> str | None:
    """Return POSIX path relative to `repo_root`, or None if outside the repo."""
    if not raw_path:
        return ""
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = repo_root / candidate
    try:
        rel = candidate.resolve().relative_to(repo_root)
    except (OSError, ValueError):
        return None
    posix = rel.as_posix()
    return "" if posix == "." else posix


def _is_exempt(rel_path: str) -> bool:
    if not rel_path:
        return False
    norm = rel_path
    while norm.startswith("./"):
        norm = norm[2:]
    return any(norm.startswith(prefix) or norm == prefix.rstrip("/") for prefix in EXEMPT_DIRS)


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        return _allow()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return _deny(
            "repoloop enforcement hook received invalid JSON.",
            "Hook input could not be parsed; retry using repoloop MCP tools.",
        )
    if not isinstance(payload, dict):
        return _allow()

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

    cwd = payload.get("cwd") or payload.get("workspace_root")
    if not cwd:
        paths = payload.get("workspacePaths")
        if isinstance(paths, list) and paths:
            cwd = paths[0]
    repo_root = Path(cwd or os.getcwd()).resolve()

    if tool in {"Grep", "Glob", "grep", "rg", "glob", "grep_search", "find_by_name", "list_dir", "grep_files"}:
        target = (
            tool_input.get("path")
            or tool_input.get("target_directory")
            or tool_input.get("includePattern")
            or tool_input.get("SearchPath")
            or tool_input.get("DirectoryPath")
            or tool_input.get("Path")
        )
        rel = _rel_to_repo(target if isinstance(target, str) else None, repo_root)
        if rel is None or _is_exempt(rel):
            return _allow(harness=harness)
        return _deny(
            f"Blocked {tool} on indexed repository; use repoloop MCP tools instead.",
            (
                f"{tool} is disabled for indexed repository files. Use repoloop MCP tools instead: "
                "get_repo_map (structure), find_symbol / get_symbol_source (known symbol), "
                "search_code(detail='minimal', limit=3) (search), get_file_outline(detail='skeleton') "
                "(file layout), or get_change_impact (callers/tests)."
            ),
            harness=harness,
        )

    if tool in {"Read", "view", "read_file", "view_file"}:
        target = (
            tool_input.get("path")
            or tool_input.get("file_path")
            or tool_input.get("filePath")
            or tool_input.get("Path")
        )
        rel = _rel_to_repo(target if isinstance(target, str) else None, repo_root)
        if rel is None or _is_exempt(rel):
            return _allow(harness=harness)
        if Path(rel).suffix.lower() not in CODE_EXTENSIONS:
            return _allow(harness=harness)
        offset = tool_input.get("offset")
        limit = tool_input.get("limit")
        start = tool_input.get("StartLine")
        end = tool_input.get("EndLine")
        if (
            isinstance(offset, int)
            and isinstance(limit, int)
            and 1 <= limit <= MAX_NARROW_READ_LINES
        ):
            return _allow(harness=harness)
        if (
            isinstance(start, int)
            and isinstance(end, int)
            and 1 <= (end - start + 1) <= MAX_NARROW_READ_LINES
        ):
            return _allow(harness=harness)
        return _deny(
            f"Blocked full-file Read on {rel}; use repoloop MCP tools first.",
            (
                f"Full-file Read on `{rel}` is blocked. Use repoloop `get_file_outline(rel_path={rel!r}, "
                "detail='skeleton')` or `get_symbol_source(name=..., rel_path=..., context_lines=3)` instead. "
                f"If you need exact non-symbol lines for StrReplace, pass both `offset` and `limit` (<= {MAX_NARROW_READ_LINES})."
            ),
            harness=harness,
        )

    if tool in {"Task", "task", "Agent", "invoke_subagent", "spawn_agent"}:
        subagent_type = str(
            tool_input.get("subagent_type")
            or tool_input.get("agentName")
            or tool_input.get("agent_name")
            or tool_input.get("agent_type")
            or ""
        )
        prompt = str(
            tool_input.get("prompt")
            or tool_input.get("description")
            or tool_input.get("message")
            or ""
        )
        subagents = tool_input.get("Subagents")
        if isinstance(subagents, list):
            prompt = " ".join(
                str(item.get("Prompt") or "")
                for item in subagents
                if isinstance(item, dict)
            )
            if not subagent_type:
                subagent_type = "explore"
        if subagent_type in {"", "explore", "generalPurpose", "task"} and "repoloop" not in prompt.lower():
            return _deny(
                "Blocked subagent Task without repoloop MCP instructions.",
                (
                    "Every `explore` / `generalPurpose` subagent prompt must explicitly instruct "
                    "the subagent to use `repoloop` MCP tools (`get_repo_map`, `get_task_context`, "
                    "`find_symbol`, `get_symbol_source`, `search_code`, `get_file_outline`, "
                    "`get_change_impact`) instead of Grep, Glob, or full-file Read."
                ),
                harness=harness,
            )

    return _allow(harness=harness)


if __name__ == "__main__":
    raise SystemExit(main())
