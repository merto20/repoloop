Follow `AGENTS.md`. You MUST use the `repoloop` MCP server on every turn that needs repository context — no exceptions.

- **Do not** use broad grep, glob, or full-file reads on indexed source files while `repoloop` is connected. In Copilot these tools are `grep`/`rg`, `glob`, and `view`.
- Start a coding task with the core loop: `get_repo_map` → `get_task_context` → `get_symbol_source` → `get_change_impact`.
- When a symbol name is known, use `find_symbol` or `get_symbol_source` (with `context_lines=3` for edit-ready context) before `search_code`.
- Search with `limit=3`, default `detail="minimal"`, and `path_prefix` / `kind` / `language` whenever possible.
- Use `get_file_outline` with `detail="skeleton"` before reading unfamiliar files.
- After a `shellslim` failure, pass `file:line` frames to `get_task_context(locations=...)`.
- Instruct any spawned subagents to use `repoloop` MCP tools instead of grep, glob, or full-file reads.
- Respect `[index: ...]` and `[DIRTY]` warnings. Call `index_status(refresh=true)` after pulling new commits. `repoloop mcp` runs `repoloop ensure` on startup.
- Use `docindex` and `repomem` when the task needs third-party APIs or project memory. Call `repomem.precheck` before editing risky files. At wrap-up after edits, call `repomem.reflect` or `repomem.remember` for durable corrections.
- Use `sessionattach` and `localcache` only when those MCP servers are configured.
- Enable the workspace `.mcp.json` servers in a Copilot session. Copilot hooks live in `.github/hooks/repoloop.json`.
