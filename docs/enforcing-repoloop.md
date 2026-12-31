# Enforcing `repoloop` on Every Turn

Prompt rules alone (`AGENTS.md`, `.cursor/rules/*.mdc`) are **soft guidance**: AI coding agents still fall back to built-in `Grep`, `Glob`, and full-file `Read` once they know a file path or prepare an edit.

To guarantee `repoloop` is used on **every turn with no exceptions**, combine four layers:

1. **Hard `PreToolUse` hook** — blocks `Grep`, `Glob`, full-file `Read` on indexed source files, and subagents spawned without `repoloop` instructions.
2. **Strict always-applied rules** — replaces soft _"Prefer"_ phrasing with explicit _"Do not"_ and edit-gating rules.
3. **Edit-ready `repoloop` reads** — uses `get_symbol_source(..., context_lines=3)` so agents don't need a follow-up `Read` before `StrReplace`.
4. **Session telemetry auditing** — turns on `[mcp] telemetry = true` so `uv run --package repoloop-core suite-stats --session` verifies `repoloop` usage. Check `shellslim` when commands ran. Check `docindex` and `repomem` when those servers are configured.

An AI coding agent or developer can follow Steps 1–5 below verbatim to set this up in any repository.

---

## Step 1: Configure the `repoloop` MCP Server

Ensure `.repoloop.toml` exists at the repository root with telemetry enabled:

```toml
[mcp]
default_max_tokens = 500
hard_max_tokens = 2000
default_detail = "minimal"
tokenizer = "auto"
telemetry = true
session_ttl_secs = 3600
```

Configure the stdio MCP server for your editor (see [Agent Integration](./agent-integration.md) for full `.cursor/mcp.json`, `.mcp.json`, `.vscode/mcp.json`, and `.agents/mcp_config.json` examples). Prefer `repoloop init` for a new repo. Use `repoloop build --full` only to recover a bad index.

```bash
repoloop init
```

`repoloop mcp` runs `repoloop ensure` before stdio starts, so a new session picks up commits without a manual rebuild. Optional Cursor `sessionStart` hook: `.cursor/hooks/ensure-index.py`.

---

## Step 2: Install the Hard `PreToolUse` Enforcement Hook

### Create the hook script (`.cursor/hooks/enforce-repoloop.py`)

This zero-dependency Python 3 script intercepts `Grep`, `Glob`, `Read`, and `Task`:

- **Denies `Grep` and `Glob`** on indexed repository paths (allows `.cursor/`, `.vscode/`, `.github/`, `.git/`, `.claude/`, `.agents/`, and paths outside the repo).
- **Denies full-file `Read`** (or `limit > 80`) on indexed source code files (`.py`, `.ts`, `.tsx`, `.js`, `.jsx`, `.go`, `.rs`, `.java`, etc.), directing the agent to `get_file_outline(detail="skeleton")` or `get_symbol_source(context_lines=3)`.
- **Allows narrow `Read(offset=..., limit<=80)`** so edits to non-symbol lines (like top-level imports) are never deadlocked, and allows reading config/docs/non-code files.
- **Denies `Task` subagents** (`explore` / `generalPurpose`) whose prompt does not explicitly mention `repoloop`.

Copy `.cursor/hooks/enforce-repoloop.py` from this repository (or create it with the script below) and make it executable:

```bash
mkdir -p .cursor/hooks
chmod +x .cursor/hooks/enforce-repoloop.py
```

```python
#!/usr/bin/env python3
"""Cursor preToolUse hook that enforces repoloop MCP usage on every turn."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

CODE_EXTENSIONS = frozenset(
    {
        ".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
        ".go", ".rs", ".java", ".kt", ".c", ".cc", ".cpp", ".h", ".hpp",
        ".cs", ".rb", ".php", ".swift", ".scala",
    }
)
EXEMPT_DIRS = (".cursor/", ".vscode/", ".github/", ".git/", ".claude/")
MAX_NARROW_READ_LINES = 80


def _allow() -> int:
    print(json.dumps({"permission": "allow"}))
    return 0


def _deny(user_message: str, agent_message: str) -> int:
    print(json.dumps({"permission": "deny", "user_message": user_message, "agent_message": agent_message}))
    return 0


def _rel_to_repo(raw_path: str | None, repo_root: Path) -> str | None:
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
    return any(norm.startswith(p) or norm == p.rstrip("/") for p in EXEMPT_DIRS)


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

    tool = str(payload.get("tool_name") or payload.get("tool") or "")
    tool_input = payload.get("tool_input") or payload.get("input") or payload.get("arguments") or {}
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except json.JSONDecodeError:
            tool_input = {}
    if not isinstance(tool_input, dict):
        tool_input = {}

    repo_root = Path(payload.get("cwd") or payload.get("workspace_root") or os.getcwd()).resolve()

    if tool in {"Grep", "Glob"}:
        rel = _rel_to_repo(tool_input.get("path") or tool_input.get("target_directory"), repo_root)
        if rel is None or _is_exempt(rel):
            return _allow()
        return _deny(
            f"Blocked {tool} on indexed repository; use repoloop MCP tools instead.",
            f"{tool} is disabled for indexed repository files. Use repoloop MCP tools instead: "
            "get_repo_map, find_symbol, get_symbol_source, search_code(detail='minimal', limit=3), "
            "get_file_outline(detail='skeleton'), or get_change_impact.",
        )

    if tool == "Read":
        if "old_string" in tool_input or "new_string" in tool_input or "contents" in tool_input:
            return _allow()
        rel = _rel_to_repo(tool_input.get("path") or tool_input.get("file_path"), repo_root)
        if rel is None or _is_exempt(rel) or Path(rel).suffix.lower() not in CODE_EXTENSIONS:
            return _allow()
        offset, limit = tool_input.get("offset"), tool_input.get("limit")
        if isinstance(offset, int) and isinstance(limit, int) and 1 <= limit <= MAX_NARROW_READ_LINES:
            return _allow()
        return _deny(
            f"Blocked full-file Read on {rel}; use repoloop MCP tools first.",
            f"Full-file Read on `{rel}` is blocked. Use repoloop `get_file_outline(rel_path={rel!r}, "
            "detail='skeleton')` or `get_symbol_source(name=..., rel_path=..., context_lines=3)`. "
            f"For non-symbol lines before StrReplace, pass both `offset` and `limit` (<= {MAX_NARROW_READ_LINES}).",
        )

    if tool == "Task":
        subagent_type = str(tool_input.get("subagent_type") or "")
        prompt = str(tool_input.get("prompt") or "")
        if subagent_type in {"", "explore", "generalPurpose"} and "repoloop" not in prompt.lower():
            return _deny(
                "Blocked subagent Task without repoloop MCP instructions.",
                "Every `explore` / `generalPurpose` subagent prompt must explicitly instruct "
                "the subagent to use `repoloop` MCP tools instead of Grep, Glob, or full-file Read.",
            )

    return _allow()


if __name__ == "__main__":
    raise SystemExit(main())
```

### Register the hook in Cursor (`.cursor/hooks.json`)

```json
{
  "version": 1,
  "hooks": {
    "sessionStart": [
      {
        "command": ".cursor/hooks/ensure-index.py",
        "timeout": 120,
        "failClosed": false
      }
    ],
    "postToolUse": [
      {
        "command": ".cursor/hooks/memory-precheck.py",
        "matcher": "StrReplace|Write",
        "timeout": 20,
        "failClosed": false
      }
    ],
    "stop": [
      {
        "command": ".cursor/hooks/memory-reflect.py",
        "timeout": 5,
        "failClosed": false,
        "loop_limit": 1
      }
    ],
    "preToolUse": [
      {
        "command": ".cursor/hooks/enforce-repoloop.py",
        "matcher": "Grep|Glob|Task",
        "timeout": 5,
        "failClosed": true
      },
      {
        "command": ".cursor/hooks/shellslim-hook.py",
        "matcher": "Shell",
        "timeout": 5,
        "failClosed": false
      }
    ]
  }
}
```

> **Note:** `"failClosed": true` guarantees the hook never silently falls open on error. Cursor reloads `.cursor/hooks.json` on save (restart Cursor if it does not appear in **Settings -> Hooks**). `Read` is intentionally omitted from Cursor's `preToolUse` matcher because Cursor's `StrReplace` triggers an internal `Read` check before applying edits; full-file reads in Cursor are governed by `.cursor/rules/repoloop.mdc` + `AGENTS.md`, while Claude Code's `PreToolUse` hook below can enforce `Read` directly.

### Register the hook in Claude Code (`.claude/settings.json`)

Claude Code hooks use PascalCase events and nested `{matcher, hooks:[{type, command}]}` entries. The packaged scripts detect Claude payloads from `transcript_path` or `permission_mode` and emit `hookSpecificOutput`. Copy the dual-format scripts into `.claude/hooks/`. `init --with-companions` installs the memory-loop scripts; copy `enforce-repoloop.py` and `shellslim-hook.py` when you want the same hard enforcement as this dogfood repo.

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 .claude/hooks/ensure-index.py"
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Grep|Glob|Read|Task|Agent",
        "hooks": [
          {
            "type": "command",
            "command": "python3 .claude/hooks/enforce-repoloop.py"
          }
        ]
      },
      {
        "matcher": "Bash|PowerShell",
        "hooks": [
          {
            "type": "command",
            "command": "python3 .claude/hooks/shellslim-hook.py"
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Edit|Write",
        "hooks": [
          {
            "type": "command",
            "command": "python3 .claude/hooks/memory-precheck.py"
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 .claude/hooks/memory-reflect.py"
          }
        ]
      }
    ]
  }
}
```

### Register the hook in VS Code / GitHub Copilot (`.github/hooks/repoloop.json`)

Copilot hooks use camelCase events and `additionalContext` / `permissionDecision`. `agentStop` mines the transcript and returns `{}`. The packaged hook scripts accept both Cursor and Copilot payloads. Trust the workspace and keep `chat.useHooks` enabled.

```json
{
  "version": 1,
  "hooks": {
    "sessionStart": [
      {
        "type": "command",
        "command": "python3 .github/hooks/ensure-index.py",
        "timeoutSec": 120
      }
    ],
    "preToolUse": [
      {
        "type": "command",
        "command": "python3 .github/hooks/enforce-repoloop.py",
        "timeoutSec": 5
      },
      {
        "type": "command",
        "command": "python3 .github/hooks/shellslim-hook.py",
        "timeoutSec": 5
      }
    ],
    "postToolUse": [
      {
        "type": "command",
        "command": "python3 .github/hooks/memory-precheck.py",
        "timeoutSec": 20
      }
    ],
    "agentStop": [
      {
        "type": "command",
        "command": "python3 .github/hooks/memory-reflect.py",
        "timeoutSec": 5
      }
    ]
  }
}
```

`init --with-companions` installs the memory-loop scripts and `repoloop.json`. Copy `enforce-repoloop.py` and `shellslim-hook.py` into `.github/hooks/` when you want the same hard enforcement as this dogfood repo.

### Register the hook in Antigravity IDE (`.agents/hooks.json`)

Antigravity hooks live in workspace `.agents/hooks.json`. Relative `command` paths resolve from `.agents/`. Payloads are camelCase. Copy the dual-format scripts into `.agents/hooks/`. `init --with-companions` installs the memory-loop scripts; copy `enforce-repoloop.py` and `shellslim-hook.py` when you want the same hard enforcement as this dogfood repo. PreToolUse deny must exit `0` and print `{"decision":"deny","reason":"..."}` because workspace hooks fail open on script errors.

```json
{
  "repoloop-session": {
    "SessionStart": [
      {
        "type": "command",
        "command": "python3 ./hooks/ensure-index.py",
        "timeout": 120
      }
    ]
  },
  "repoloop-enforce": {
    "PreToolUse": [
      {
        "matcher": "grep_search|find_by_name|list_dir|read_file|view_file|invoke_subagent",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ./hooks/enforce-repoloop.py",
            "timeout": 5
          }
        ]
      }
    ]
  },
  "repoloop-shellslim": {
    "PreToolUse": [
      {
        "matcher": "run_command",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ./hooks/shellslim-hook.py",
            "timeout": 5
          }
        ]
      }
    ]
  },
  "repoloop-precheck": {
    "PostToolUse": [
      {
        "matcher": "write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ./hooks/memory-precheck.py",
            "timeout": 20
          }
        ]
      }
    ]
  },
  "repoloop-reflect": {
    "Stop": [
      {
        "type": "command",
        "command": "python3 ./hooks/memory-reflect.py",
        "timeout": 5
      }
    ]
  }
}
```

---

### Register the hook in Codex (`.codex/hooks.json`)

Codex hooks live in trusted-project `.codex/hooks.json` or inline `[hooks]` in `.codex/config.toml`. Prefer one format per layer. Payloads include `session_id`, `transcript_path`, `permission_mode`, `hook_event_name`, `model`, and `turn_id`. Copy the dual-format scripts into `.codex/hooks/`. `init --with-companions` installs the memory-loop scripts; copy `enforce-repoloop.py` and `shellslim-hook.py` when you want the same hard enforcement as this dogfood repo. Resolve commands from the git root because Codex may start in a subdirectory. Review and trust new hooks with `/hooks`. PreToolUse deny must exit `0` and print `hookSpecificOutput.permissionDecision`.

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$(git rev-parse --show-toplevel)/.codex/hooks/ensure-index.py\""
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Bash|apply_patch|read_file|grep_files|list_dir|spawn_agent|Agent",
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$(git rev-parse --show-toplevel)/.codex/hooks/enforce-repoloop.py\""
          }
        ]
      },
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$(git rev-parse --show-toplevel)/.codex/hooks/shellslim-hook.py\""
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "apply_patch|Edit|Write",
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$(git rev-parse --show-toplevel)/.codex/hooks/memory-precheck.py\""
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$(git rev-parse --show-toplevel)/.codex/hooks/memory-reflect.py\""
          }
        ]
      }
    ]
  }
}
```

---

## Step 3: Install Strict Always-Applied Rules

Create `.cursor/rules/repoloop.mdc` (`alwaysApply: true`), `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, and `.github/copilot-instructions.md` using **hard rules** instead of soft _"prefer"_ language:

```markdown
---
description: Enforce repoloop MCP server usage on every AI turn without exception
alwaysApply: true
---

# repoloop MCP (Mandatory)

You MUST use the `repoloop` MCP server on every turn that needs repository context. No exceptions. If the tools are unavailable, tell the user that `repoloop` is not connected before falling back.

## Hard rules

- **Do not** call `Grep`, `Glob`, or full-file `Read` on indexed source files while `repoloop` is connected.
- **Before editing** any existing symbol with `StrReplace`, call `get_symbol_source` (with `context_lines=3` when surrounding lines are needed) and `get_change_impact`.
- **Subagents (`Task`):** Every `explore` or `generalPurpose` subagent prompt MUST explicitly instruct the subagent to use `repoloop` MCP tools instead of `Grep`, `Glob`, or full-file `Read`.
- Narrow `Read(offset=..., limit<=80)` is allowed only for non-symbol lines (e.g. top-level imports) immediately before `StrReplace`.
```

Point `CLAUDE.md` and `GEMINI.md` at `AGENTS.md`:

```markdown
Follow `AGENTS.md`. Use the `repoloop` MCP server on every turn that needs repository context — no exceptions.
```

---

## Step 4: Use `context_lines` for Edit-Ready Symbol Reads

A common reason agents bypass `repoloop` is needing 2–3 lines above or below a function for `StrReplace`. Pass `context_lines` to `get_symbol_source`:

```text
get_symbol_source(name="verify_token", rel_path="src/auth/tokens.py", context_lines=3)
```

`get_symbol_source`, `get_file_outline`, and `get_changed_context` automatically read dirty files from the working tree, so no rebuild is needed during iterative edits.

---

## Step 5: Verify & Audit

### 1. Test the hook script directly

```bash
# Should deny Grep on src/
echo '{"tool_name":"Grep","tool_input":{"path":"packages"}}' | .cursor/hooks/enforce-repoloop.py

# Should deny full-file Read on a Python file
echo '{"tool_name":"Read","tool_input":{"path":"packages/repoloop/src/repoloop/cli.py"}}' | .cursor/hooks/enforce-repoloop.py

# Should allow narrow Read (<= 80 lines) for StrReplace context
echo '{"tool_name":"Read","tool_input":{"path":"packages/repoloop/src/repoloop/cli.py","offset":1,"limit":40}}' | .cursor/hooks/enforce-repoloop.py

# Should deny Task without repoloop in prompt
echo '{"tool_name":"Task","tool_input":{"subagent_type":"explore","prompt":"find all queries"}}' | .cursor/hooks/enforce-repoloop.py

# Should allow Task that mentions repoloop
echo '{"tool_name":"Task","tool_input":{"subagent_type":"explore","prompt":"Use repoloop MCP tools to find all queries"}}' | .cursor/hooks/enforce-repoloop.py
```

### 2. Audit real agent sessions with telemetry

After any coding session, run:

```bash
uv run --package repoloop-core suite-stats --session
```

Confirm `Calls` > 0 for `repoloop`. Confirm `shellslim` ran when the session executed commands. Check `docindex` and `repomem` when those servers are configured. Do not require `sessionattach` or `localcache` unless those MCP servers were enabled. Inspect token savings plus per-tool counts.
