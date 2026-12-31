# Agent instructions

You MUST use the `repoloop` MCP server on every turn that needs repository context — no exceptions.

If the MCP tools are unavailable, tell the user that `repoloop` is not connected before falling back to local reads.

## Hard rules

- **Do not** call `Grep`, `Glob`, or full-file `Read` on indexed source files while `repoloop` is connected. Cursor enforces this with `.cursor/hooks.json`. Copilot enforces it with `.github/hooks/repoloop.json`. Claude Code enforces it with `.claude/settings.json`. Antigravity IDE enforces it with `.agents/hooks.json`. Codex enforces it with `.codex/hooks.json`.
- **Before editing** any existing symbol, call `get_symbol_source` (pass `context_lines=3` for surrounding lines needed by `StrReplace`) and `get_change_impact`.
- **Subagents:** Whenever launching a subagent (`Task`), explicitly instruct it in its prompt to use `repoloop` MCP tools instead of `Grep`, `Glob`, or full-file `Read`.
- Narrow `Read(offset=..., limit<=80)` is allowed only for non-symbol lines (such as file headers or imports) right before editing.

## Core loop

A coding task starts with this loop:

1. Orient with `get_repo_map`. Scope with `path_prefix` when the area is known.
2. Start the task with `get_task_context`. Request more source only if the bundle is not enough.
3. Read the code you will change with `get_symbol_source`. Disambiguate with `rel_path` or `line`. Use `context_lines=2..5` for edit-ready context, and `from_line=N` to continue truncated output.
4. Before editing a symbol, call `get_change_impact`. Treat `[ambiguous]` and `[unresolved]` as incomplete.

Use these only when the core loop needs them:

- Known symbol name -> `find_symbol` or `get_symbol_source` before `search_code`.
- Search -> `search_code` with `limit=3`, default `detail="minimal"`, and `path_prefix` / `kind` / `language`. Escalate to `detail="signature"` or `get_symbol_source` before `detail="full"`.
- Unfamiliar file -> `get_file_outline` with `detail="skeleton"` before reading raw lines.
- Broader graph checks -> `get_dependencies` with `depth=1` and a specific `direction`.
- Local edits -> `get_changed_context` with `detail="symbols"` first. Use `detail="hunks"` only when the symbol summary is not enough.

After a test, lint, or build failure, run the command through `shellslim`, then pass the `file:line` frames as `get_task_context(locations=...)` or `map_locations(traceback_text=...)`.

## Secondary tools

Use these after the core loop, and only when the task needs them:

1. Run tests, linters, typecheckers, git summaries, and package installs through `shellslim` (`uv run --package repoloop-shell shellslim -- <command>`). Use `shellslim log <id>` if a compressed result is not enough.
2. Use `docindex` (`resolve_library` → `get_api_signature` / `query_docs`) for third-party APIs instead of guessing.
3. Call `repomem.precheck` before editing risky files, `remember` non-obvious gotchas or failed attempts, `reflect` at wrap-up after edits, `audit` when memories may be stale, and `get_ticket_brief` when starting from an issue or spec.
4. If the `sessionattach` MCP server is configured, attach to an already-running Chrome, tmux, database proxy, or debug adapter. Call `list_targets` then `attach_session`. Do not launch a fresh unauthenticated session. After runtime `file:line` frames, pass them to `repoloop` `get_task_context(locations=...)`.
5. If the `localcache` MCP server is configured, call `cache_put` after a large tool result and keep the handle. Call `cache_get` only for the slice needed this turn. After compaction, `cache_list` then `cache_get`. Do not dump the whole cache into the prompt.

## Token and freshness rules

- Keep responses within the default `max_tokens` budget. Raise it only when results are truncated or insufficient.
- Avoid re-fetching unchanged code. Keep a stable `session_id` and pass `exclude_seen=true` on `search_code` and `get_symbol_source`. Use `force_refresh=true` only to re-read on purpose, and `reset_context=true` after context compaction.
- Respect `[index: ...]` and `[DIRTY]` warnings. `get_symbol_source`, `get_file_outline`, and `get_changed_context` already read dirty files from the working tree. Verify hits from `search_code`, `find_symbol`, `get_dependencies`, `get_change_impact`, and `get_task_context` against the working copy when a file is dirty or the index is stale.
- Call `index_status(refresh=true)` after pulling new commits. `repoloop mcp` runs `repoloop ensure` on startup. If the index is missing or badly drifted, run `repoloop ensure`. Use `repoloop build --full` only to recover from a bad index.
- Audit usage with `uv run --package repoloop-core suite-stats --session`. A normal coding session should show `repoloop` calls. `shellslim` should appear when commands ran.
- Pass the same `task_id` across all `repoloop` calls for a single coding task, if `telemetry = true`.
