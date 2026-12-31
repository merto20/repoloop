# Companion tools

This workspace ships six local tools that sit beside `repoloop`. Shared agent rules live in `AGENTS.md`.

## Defaults after the coding-task eval

Keep a companion on the default path only when the eval scores moved. Current results are in [`eval/results/companions.md`](../eval/results/companions.md).

| Tool            | Default | Why                                                                                                            |
| :-------------- | :------ | :------------------------------------------------------------------------------------------------------------- |
| `shellslim`     | yes     | Failing pytest output dropped from 1948 to 504 tokens.                                                         |
| `docindex`      | yes     | The API lookup used 592 tokens versus 89308 for lockfile and package reads.                                    |
| `repomem`       | yes     | `precheck` returned a gotcha that source search could not see, and a later catalog/MEMORY lookup recovered it. |
| `sessionattach` | no      | None of the 10 coding tasks needed a live session.                                                             |
| `localcache`    | no      | None of the 10 coding tasks needed a spilled tool result.                                                      |

`repoloop init` writes MCP configs for `repoloop`, `docindex`, and `repomem`. Pass `--sessionattach` or `--localcache` when a repo needs those servers.

## Tools

| Tool            | Role                                                         | Session stats                                                  |
| :-------------- | :----------------------------------------------------------- | :------------------------------------------------------------- |
| `repoloop`     | Read-only code intelligence MCP                              | `uv run --package repoloop repoloop stats --session`         |
| `shellslim`     | Compress test, lint, git, and package-manager output         | `uv run --package repoloop-shell shellslim stats --session`         |
| `docindex`      | Lockfile-pinned third-party docs and API signatures          | `uv run --package repoloop-docs docindex stats --session`           |
| `repomem`       | Git-tracked project memory and ticket/spec briefs            | `uv run --package repoloop-mem repomem --repo . stats`              |
| `sessionattach` | Attach to live Chrome, tmux, DB proxy, and debugger sessions | `uv run --package repoloop-attach sessionattach stats --session` |
| `localcache`    | Disk cache for large tool outputs and short prompt handles   | `uv run --package repoloop-cache localcache stats --session`       |

Audit the whole stack with:

```bash
uv run --package repoloop-core suite-stats --session
```

## shellslim

```bash
uv run --package repoloop-shell shellslim -- pytest -q
uv run --package repoloop-shell shellslim -- git status --short
uv run --package repoloop-shell shellslim diff -- ruff check packages tests
uv run --package repoloop-shell shellslim stats --session
uv run --package repoloop-shell shellslim log <id>
```

Failed commands keep `exit_code` and `file:line` frames. After a failure, pass those frames to `repoloop` `map_locations` or `get_task_context(locations=...)`. Full output is spilled to `~/.cache/shellslim/logs/`. Override the cache with `SHELLSLIM_CACHE_DIR`.

Cursor routes matching `Shell` commands through `.cursor/hooks/shellslim-hook.py`.

## docindex

```bash
uv run --package repoloop-docs docindex sync --repo .
uv run --package repoloop-docs docindex list
uv run --package repoloop-docs docindex sig pypi:lancedb@0.42.1 Table.search
uv run --package repoloop-docs docindex query pypi:lancedb@0.42.1 "hybrid search"
uv run --package repoloop-docs docindex mcp
```

MCP flow: `resolve_library` → `get_api_signature` or `query_docs`. `list_libraries` shows the local registry. The cache is `~/.cache/docindex/registry.sqlite`. Override it with `DOCINDEX_CACHE_DIR`.

## repomem

```bash
uv run --package repoloop-mem repomem --repo . precheck --path AGENTS.md
uv run --package repoloop-mem repomem --repo . catalog
uv run --package repoloop-mem repomem --repo . search "dirty"
uv run --package repoloop-mem repomem --repo . audit
uv run --package repoloop-mem repomem --repo . reflect --kind gotcha --title "Dirty files" --text "Read the working tree when a file is dirty."
uv run --package repoloop-mem repomem --repo . mine
uv run --package repoloop-mem repomem --repo . brief docs/configuration.md
uv run --package repoloop-mem repomem --repo . list
uv run --package repoloop-mem repomem mcp --repo .
```

MCP tools: `remember`, `recall`, `precheck`, `catalog`, `audit`, `reflect`, `mine`, `resolve`, `memory_stats`, `get_ticket_brief`, `list_open_specs`.

Call `precheck` before editing risky files, `remember` non-obvious gotchas or failed attempts, `reflect` at wrap-up after edits, and `get_ticket_brief` when starting from an issue or spec. `audit` reports stale paths/symbols, duplicates, and repeated failures; `--apply` marks only stale path/symbol events obsolete. `mine` proposes candidates from Cursor transcripts, VS Code Copilot workspace transcripts, Copilot CLI session logs, Claude Code project transcripts, and Antigravity IDE conversation logs, and writes only named ids. Pass `--transcripts` to mine one directory or file. The stop hook mines the current transcript and writes user corrections with no extra agent turn. The source of truth is `.repomem/events.jsonl`. The derived FTS index lives under `~/.cache/repomem/`. Override that cache with `REPOMEM_CACHE_DIR`.

Optional `.repoloop.toml` setting `memory_file = ".repomem/events.jsonl"` lets `repoloop` attach matching notes during task and impact lookups.

## sessionattach

```bash
uv run --package repoloop-attach sessionattach list
uv run --package repoloop-attach sessionattach mcp
uv run --package repoloop-attach sessionattach stats --session
```

MCP flow: `list_targets` → `attach_session` → backend tools → `detach_session`. Missing Chrome, tmux, database, or DAP endpoints return the start command. Detach leaves the user process running. Chrome attach needs `--extra chrome`. Database queries are read-only. Debugger attach is inspect-only.

Allowlists live in optional `.sessionattach.toml` or `SESSIONATTACH_*` environment variables. The cache is `~/.cache/sessionattach/`. Override it with `SESSIONATTACH_CACHE_DIR`.

## localcache

```bash
uv run --package repoloop-cache localcache mcp
uv run --package repoloop-cache localcache stats --session
```

MCP flow: `cache_put` → keep the handle → `cache_get` a bounded slice. `cache_peek` returns metadata only. After compaction, `cache_list` then `cache_get`. `cache_invalidate` drops path-keyed entries after edits. The cache is `~/.cache/localcache/`. Override it with `LOCALCACHE_CACHE_DIR`. Session idle timeout defaults to 3600 seconds (`LOCALCACHE_SESSION_TTL_SECS`).

## MCP servers

Default `repoloop init` configs start three stdio servers:

- `repoloop`
- `docindex`
- `repomem`

This dogfood workspace also enables `sessionattach` and `localcache`. `shellslim` stays a CLI/hook, not an MCP server. Parameter schemas are in [MCP Tools Reference](./mcp-tools-reference.md). IDE setup is in [Agent Integration](./agent-integration.md).
