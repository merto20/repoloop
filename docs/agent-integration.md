# Agent Integration

Start a local agent session with `repoloop init`, then enable the MCP servers it writes. Install the CLIs as user tools first so `repoloop`, `docindex`, and `repomem` are on PATH for the editor; see the README install steps. The default servers are `repoloop`, `docindex`, and `repomem`. Run tests, linters, and builds through `shellslim`. Shared rules live in `AGENTS.md`.

A coding task starts with `get_repo_map` → `get_task_context` → `get_symbol_source` → `get_change_impact`. Pass `--sessionattach` or `--localcache` to `init` when those servers are needed; re-running `init` with either flag adds only the flagged servers to existing MCP configs. `repoloop mcp` refreshes the local index to git HEAD before stdio starts. Pass `--no-ensure` to skip that refresh. Dirty working trees keep the commit index; MCP source tools still read uncommitted files live.

---

## VS Code / GitHub Copilot (`.mcp.json`)

Copilot reads workspace-root `.mcp.json`. `repoloop init` writes that file with `--repo .` because portable Copilot config does not expand `${workspaceFolder}`. Select the Copilot session target, start the servers, and confirm a `get_repo_map` call.

```json
{
  "mcpServers": {
    "repoloop": {
      "type": "stdio",
      "command": "repoloop",
      "args": ["mcp", "--repo", "."]
    },
    "docindex": {
      "type": "stdio",
      "command": "docindex",
      "args": ["mcp"]
    },
    "repomem": {
      "type": "stdio",
      "command": "repomem",
      "args": ["mcp", "--repo", "."]
    }
  }
}
```

If installed via `uv` inside a local checkout rather than `uv tool install`:

```json
{
  "mcpServers": {
    "repoloop": {
      "type": "stdio",
      "command": "uv",
      "args": [
        "run",
        "--directory",
        ".",
        "--package",
        "repoloop",
        "--extra",
        "fastembed",
        "repoloop",
        "mcp",
        "--repo",
        "."
      ]
    },
    "docindex": {
      "type": "stdio",
      "command": "uv",
      "args": [
        "run",
        "--directory",
        ".",
        "--package",
        "repoloop-docs",
        "docindex",
        "mcp"
      ]
    },
    "repomem": {
      "type": "stdio",
      "command": "uv",
      "args": [
        "run",
        "--directory",
        ".",
        "--package",
        "repoloop-mem",
        "repomem",
        "mcp",
        "--repo",
        "."
      ]
    }
  }
}
```

This repository uses that local-checkout form, with `--no-startup-sync` because the index is built locally. The dogfood MCP files here also enable `sessionattach` and `localcache`.

`.vscode/mcp.json` remains for the deprecated Local harness. Copilot can forward eligible Local servers, but new VS Code setup should use `.mcp.json`. `init --with-companions` also installs Copilot memory hooks under `.github/hooks/`.

---

## Claude Code (`.mcp.json`)

Claude Code uses the same workspace-root `.mcp.json` file as Copilot. `init` also writes `CLAUDE.md` when it is missing. `init --with-companions` installs Claude memory hooks in `.claude/settings.json` and copies the scripts into `.claude/hooks/`.

```json
{
  "mcpServers": {
    "repoloop": {
      "command": "repoloop",
      "args": ["mcp", "--repo", "."]
    },
    "docindex": {
      "command": "docindex",
      "args": ["mcp"]
    },
    "repomem": {
      "command": "repomem",
      "args": ["mcp", "--repo", "."]
    }
  }
}
```

Claude hooks use PascalCase events and `hookSpecificOutput`. SessionStart and PostToolUse inject `additionalContext`. PreToolUse deny uses `permissionDecision`. Stop mines the transcript for user corrections and returns `{}`. It does not start another turn.

---

## Antigravity IDE (`.agents/mcp_config.json`)

Antigravity IDE reads workspace servers from `.agents/mcp_config.json` and global servers from `~/.gemini/config/mcp_config.json`. `init` writes the workspace file and `GEMINI.md` when it is missing. `AGENTS.md` also loads automatically. `init --with-companions` copies memory-loop scripts into `.agents/hooks/` and registers them in `.agents/hooks.json`. Relative hook commands resolve from `.agents/`.

```json
{
  "mcpServers": {
    "repoloop": {
      "command": "repoloop",
      "args": ["mcp", "--repo", "."]
    },
    "docindex": {
      "command": "docindex",
      "args": ["mcp"]
    },
    "repomem": {
      "command": "repomem",
      "args": ["mcp", "--repo", "."]
    }
  }
}
```

Antigravity hooks use camelCase payloads (`conversationId`, `transcriptPath`, `hookEventName`, `toolCall`). SessionStart injects `injectSteps` with a `systemMessage`. PreToolUse deny uses `{"decision":"deny","reason":"..."}`. PostToolUse can only replace tool output through `overwriteResult`. Stop mines the transcript for user corrections and returns `{}`. It does not continue the turn.

---

## Codex (`.codex/config.toml`)

Codex reads project MCP servers from `.codex/config.toml` in trusted projects, and user servers from `~/.codex/config.toml`. `init` merges `[mcp_servers.*]` tables into the project file and leaves unrelated Codex settings unchanged. `AGENTS.md` loads automatically. `init --with-companions` copies memory-loop scripts into `.codex/hooks/` and registers them in `.codex/hooks.json`. Prefer `hooks.json` over inline `[hooks]` in the same layer. Review and trust new hooks with `/hooks`.

```toml
[mcp_servers.repoloop]
command = "repoloop"
args = ["mcp", "--repo", "."]

[mcp_servers.docindex]
command = "docindex"
args = ["mcp"]

[mcp_servers.repomem]
command = "repomem"
args = ["mcp", "--repo", "."]
```

Codex hooks use PascalCase events and Claude-compatible `hookSpecificOutput`. Detect Codex from `turn_id` or `model` before Claude `transcript_path`. SessionStart and PostToolUse inject `additionalContext`. PreToolUse deny uses `permissionDecision`. `apply_patch` matches `Edit|Write`. Stop mines the transcript for user corrections and returns `{}`. It does not start another turn.

---

## Cursor (`.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "repoloop": {
      "command": "repoloop",
      "args": ["mcp", "--repo", "${workspaceFolder}"]
    },
    "docindex": {
      "command": "docindex",
      "args": ["mcp"]
    },
    "repomem": {
      "command": "repomem",
      "args": ["mcp", "--repo", "${workspaceFolder}"]
    }
  }
}
```

---

## Optional MCP servers

`sessionattach` and `localcache` stay off the default path. Add them during `init`, or later without rebuilding:

```bash
repoloop init --sessionattach
repoloop init --localcache
```

Then include the matching server entries:

```json
"sessionattach": {
  "command": "sessionattach",
  "args": ["mcp"]
},
"localcache": {
  "command": "localcache",
  "args": ["mcp"]
}
```

VS Code Copilot uses the same `.mcp.json` entries. The Local harness still reads `"servers"` in `.vscode/mcp.json`. Antigravity IDE uses the same command entries in `.agents/mcp_config.json` without a `type` field.

---

## Recommended `AGENTS.md` / `.github/copilot-instructions.md` Snippet

Add this snippet to target repositories so agents start every coding task with the core `repoloop` loop. Companion tools stay secondary. For **hard enforcement on every turn** (using `PreToolUse` hooks + strict rules + telemetry auditing), see [docs/enforcing-repoloop.md](./enforcing-repoloop.md):

```markdown
## Codebase Search & Navigation (`repoloop` MCP)

- Use the `repoloop` MCP server for every AI task that needs repository context. Do not use broad grep, glob, or full-file reads on indexed source files while it is connected.
- Start a coding task with the core loop: `get_repo_map` → `get_task_context` → `get_symbol_source` → `get_change_impact`.
- After a `shellslim` failure, pass `file:line` frames as `get_task_context(locations=...)` or `map_locations(traceback_text=...)`.
- When a symbol name is known, use `find_symbol` or `get_symbol_source` before `search_code`.
- Start `search_code` with `limit=3` and default `detail="minimal"`. Use `path_prefix`, `kind`, and `language` whenever possible. Escalate to `detail="signature"` or `get_symbol_source` before `detail="full"`.
- For large or unfamiliar files, call `get_file_outline` with `detail="skeleton"` before reading raw lines.
- Read code with `get_symbol_source`. Disambiguate with `rel_path` or `line`. If output is truncated, continue with `from_line=N`.
- Before editing a symbol, call `get_change_impact`. Treat `[ambiguous]` and `[unresolved]` as incomplete.
- Use `docindex` for third-party APIs and `repomem.precheck` before editing risky files.
- At wrap-up after edits, call `repomem.reflect` or `repomem.remember` for durable corrections.
- Use `sessionattach` and `localcache` only when those MCP servers are configured.
- Call `index_status(refresh=true)` after pulling new commits. `repoloop mcp` runs `repoloop ensure` on startup.
```
