# MCP Tools Reference

The suite exposes five stdio MCP servers. `shellslim` is a CLI/hook, not an MCP server.

- `repoloop mcp` serves 11 read-only, token-budgeted tools.
- `docindex mcp` serves 4 read-only documentation tools.
- `repomem mcp` serves 7 memory and ticket/spec tools.
- `sessionattach mcp` serves attach tools for live Chrome, tmux, database, and DAP sessions.
- `localcache mcp` serves 6 tools that store large outputs on disk and return short handles.

All diagnostic logging is routed strictly to `stderr` so MCP `stdout` frames are never corrupted.

---

## Response Budgets & Citations

- **Per-match `search_code` snippet cap:** max **25 lines** and **1,200 characters**. A longer snippet is excerpted around lines that match the query: the signature, enclosing `if`/`for`/`try` headers, and nearby assignments are kept, and gaps are marked with `...`. If no query term appears in the snippet, it is truncated from the start with `... [truncated]`.
- **All tools** accept `max_tokens` (positive integer). Example: `search_code(query="verify_token", detail="full", max_tokens=300)`. The default is 500, capped at 2,000 even for explicit requests. See [`[mcp]` settings](configuration.md) to change limits or select a tokenizer.
- The budget includes headers, separators and omission markers, not the MCP envelope or client prompt. The offline default is an estimate, not a guarantee of billed tokens.
- Results retain their original order. Snippets can be shortened by whole lines; symbol entries are kept whole or omitted. Very small budgets may return only a compact warning, status or `...`. Increase the budget or narrow the query to recover omitted items.
- **Citations:** Every code hit and symbol uses repo-relative `rel_path:start-end`.
- **Staleness header:** Every response begins with `[index: <state>]` (including `indexed=<sha10> | head=<sha10>` and commit distance when drifted), and appends `[DIRTY]` to any locally modified file.

---

## Local session usage

Set `telemetry = true` under `[mcp]` and restart the MCP server. After a tool call,
run `repoloop stats --session` in the same checkout with the same cache settings.
Plain `repoloop stats` still shows LanceDB statistics.

- A session lasts one MCP server process. After each successful tool response, the
  server replaces `<cache.dir>/telemetry/<checkout-hash>.json` with its totals.
  Only the last writer's session is shown, even when several servers are running.
  Disabling telemetry stops recording but leaves the last snapshot readable.
- All tools accept an optional `task_id`. Reuse it across calls for one coding task.
  Reports assign task numbers in order of first use; missing IDs are unassigned.
  No query, path, source text, task ID or request fingerprint is saved in the JSON.
- Repeats use the same task, tool, target and options. A new option combination
  for an existing target is a follow-up. Status calls are excluded from these two
  counts. Repeated-response tokens count identical response text after its first
  appearance, **not** proven savings. Largest responses use call numbers.
- Budget truncations count responses shortened by the overall token budget, not
  individual snippet caps. Token counts cover returned text only. Set
  `mcp.input_usd_per_million` to estimate the cost of sending that text once at
  your model's input rate. This excludes chat history, caching, tool schemas,
  model output and other provider charges.

## Tool Catalog

### 1. `search_code`

Native LanceDB hybrid search combining **BM25 FTS** and **cosine vector similarity** via `RRFReranker(K=60)` with SQL pre-filtering (`prefilter=True`).

- **Parameters:**
  - `query: str` (required) — Natural language or code identifier query.
  - `path_prefix: str | None = None` — Restrict to files under POSIX prefix (e.g. `src/auth/`).
  - `language: str | None = None` — Filter language (`python`, `typescript`, `go`, `rust`, `java`, `markdown`, ...).
  - `kind: str | None = None` — Filter chunk kind (`function`, `method`, `class`, `section`, `block`, `module`).
  - `limit: int = 8` — Max hits returned (clamped `1..50`).
  - `detail: "minimal" | "signature" | "full" = "minimal"` — Controls output without changing ranking:
    - `minimal`: ranked locations and qualified names (chunk kind if unnamed).
    - `signature`: adds the indexed declaration and first docstring line (up to 100 characters) when available. Other hits stay minimal.
    - `full`: previous MCP output with scores and capped source snippets, not entire files.
- **Overlapping snippets:** `full` and `repoloop query` show shared source lines once per response. Consecutive overlapping chunks of the same symbol merge when they fit the snippet caps, keeping the higher-ranked score. Otherwise, lower-ranked snippets omit already displayed ranges. `Matches` counts raw hits; `Snippets` appears when the displayed block count differs, before applying the response budget. `minimal` and `signature` retain the original hit locations.
- **Migration:** Clients that rely on snippets must now pass `detail="full"`. The `repoloop query` CLI still returns snippets. No rebuild is required.
- **Offline fallback:** If the local/remote query embedder is unavailable or configured as `none`, `search_code` automatically executes `query_type="fts"` (BM25 only) and includes a short `Note:` banner.
- **Session dedup (opt-in):** Pass the same `session_id` and `exclude_seen=true` on later `search_code` or `get_symbol_source` calls. Lines already returned in that session are omitted, and a fully repeated hit is marked `[previously returned]` without its source. A changed line is returned again. `force_refresh=true` returns the source anyway. `reset_context=true` clears the session, which is useful after the agent context is compacted. Sessions expire after `mcp.session_ttl_secs` (default 3600). This stays in memory and is off unless requested.

### 2. `find_symbol`

Exact, prefix, and qualified-name lookup against the `symbols` table (`BTree` indexed).

- **Parameters:**
  - `name: str` (required) — Symbol name or qualified name (e.g. `AuthService`, `authenticate`, `AuthService.authenticate`).
  - `kind: str | None = None` — Optional kind filter (`class`, `function`, `method`, `interface`, `type`, `constant`).
  - `path_prefix: str | None = None` — Optional repo-relative path prefix.
  - `limit: int = 20` — Max symbols returned (clamped `1..100`).

### 3. `get_symbol_source`

Returns the full source of one symbol, found by exact name. Use it after a `minimal` search or an outline to read only the code you need. The `search_code` snippet caps do not apply; only `max_tokens` limits the output.

- **Parameters:**
  - `name: str` (required) — Exact, case-sensitive name or qualified name (e.g. `verify_token`, `AuthService.authenticate`). Markdown headings and named config blocks also work when no code symbol matches.
  - `rel_path: str | None = None` — Restrict the lookup to one file.
  - `line: int | None = None` — Select the symbol containing this line, such as the start line from a search hit. Useful for overloads in the same file.
  - `from_line: int | None = None` — Start output at this line inside the symbol.
  - `context_lines: int = 0` — Include up to `0..20` surrounding lines above and below the symbol so the returned block is directly usable for edits without a separate file read.
- **Ambiguity:** If several symbols match, the response lists up to 20 candidates and no source.
- **No match:** Up to 5 similar symbols are suggested.
- **Truncation:** Output stops at a whole line and ends with `... [truncated; continue with from_line=N]`. Repeat the call with that `from_line`, keeping any `rel_path`.
- **Source:** Clean files return the indexed version. Content is read from the working copy or the indexed Git commit only when the file's SHA-256 matches the index, and the discovery denylist is enforced. If neither is available, the source is rebuilt from indexed chunks and any gaps are marked. Dirty files are parsed from the working copy, so a rebuild is not required to see the current implementation.

Example: `get_symbol_source(name="verify_token")`

````text
[index: synced | indexed=abc123 | head=abc123]
src/auth/tokens.py:4-6 `verify_token` (function)
```python
def verify_token(token: str) -> bool:
    """Verify non-empty JWT-like token."""
    return token.startswith("tok_") and len(token) > 8
```
````

### 4. `get_file_outline`

Lists all symbols declared inside a file, ordered by `start_line`.

- **Parameters:**
  - `rel_path: str` (required) — Repo-relative POSIX path (e.g. `src/auth/service.py`).
  - `detail: "full" | "skeleton" = "full"` — `full` includes qualified names, paths and short docs. `skeleton` prints the path once, then line ranges and indented declarations. If the indexed signature is missing or appears to include an implementation, the skeleton can show just the symbol kind and name.

Example: `get_file_outline(rel_path="src/auth/service.py", detail="skeleton", max_tokens=200)`

```text
[index: synced | indexed=abc123 | head=abc123]
src/auth/service.py
6-15 class AuthService:
9-11     def authenticate(self, token: str) -> bool:
13-15     def revoke(self, session_id: str) -> None:
18-20 def create_default_service() -> AuthService:
```

### 5. `get_dependencies`

Traverses `edges` (`imports`, `calls`, `inherits`, `exports`) around a file path or symbol.

- **Parameters:**
  - `target: str` (required) — Repo-relative file path or symbol name.
  - `direction: "upstream" | "downstream" | "both" = "both"`
  - `depth: int = 1` — Traversal hops (`1` or `2`).

### 6. `get_task_context`

Builds one compact bundle for a coding task, so the agent does not need a separate search, dependency, and source call.

- **Parameters:**
  - `task: str = ""` — Natural-language description of the change or question. Optional when `locations` or `traceback_text` is provided.
  - `path_prefix: str | None = None` — Restrict the initial search to files under this prefix.
  - `locations: list[str] | None = None` — Failure frames such as `src/auth/service.py:10` or `src/auth/service.py:10:4`.
  - `traceback_text: str | None = None` — Raw pytest, traceback, ruff, or `shellslim` output. Frames are parsed and mapped to enclosing symbols.
- **Contents, in priority order:** `PRIMARY` symbol, one `SOURCE` excerpt, then `MAPPED` frames when locations are supplied, then `RELATED` hits, `CALLERS`, `DEPENDS`, and `TESTS`. Duplicate locations are listed once. If the budget is tight, later sections are omitted first.
- Test files are recognized by common names such as `tests/`, `test_*.py`, and `*_test.go`.

### 7. `get_change_impact`

Lists the definition, callers, dependencies, and related tests for one symbol, without source code.

- **Parameters:**
  - `symbol: str` (required) — Exact name or qualified name.
  - `rel_path: str | None = None` — Restrict the lookup to one file.
  - `line: int | None = None` — Select the symbol containing this line.
- **Confidence:** `[resolved]` means the edge points at one indexed file or symbol. `[ambiguous]` means the bare name matches more than one symbol. `[unresolved]` means no indexed symbol matched.
- If several symbols share the name, the response lists candidates and no impact.

### 8. `get_changed_context`

Summarizes files that differ from a Git revision and the working tree.

- **Parameters:**
  - `since: str = "HEAD"` — Git revision to compare against. `HEAD` reports uncommitted changes.
  - `detail: "symbols" | "hunks" = "symbols"` — `symbols` lists added, removed, and modified symbols. `hunks` lists `@@` diff headers.
- Excluded and secret paths are omitted. `get_file_outline` and `get_symbol_source` read the working copy when the file is dirty, so a rebuild is not required to see the current implementation.

### 9. `get_repo_map`

Returns a compact directory map for initial orientation. Labels are generated from module docstrings, top-level symbols, and resolved imports. No rebuild or LLM summary is required.

- **Parameters:**
  - `path_prefix: str | None = None` — Restrict the map to files under this POSIX prefix.
- Dirty files are tagged `[DIRTY]`. Untracked files that pass discovery are listed as `untracked`. If the budget is tight, file labels are dropped first, then directories collapse to file counts.

Example: `get_repo_map(path_prefix="src/auth/", max_tokens=500)`

```text
[index: synced | indexed=abc123 | head=abc123]
src/
  auth/
    service.py  Authentication service module; imports tokens.py
    tokens.py  Token validation helpers
```

### 10. `index_status`

Reports index metadata, commit alignment, dirty working-tree files, and optionally refreshes from remote storage.

- **Parameters:**
  - `refresh: bool = False` — When `true`:
    - **Mode A:** re-reads `meta` and re-pins the latest verified table versions.
    - **Mode B:** checks remote `latest.json` and pulls a newer snapshot if available.

### 11. `map_locations`

Maps `file:line` failure frames or a raw traceback to enclosing symbols. This tool is read-only and does not run commands.

- **Parameters:**
  - `locations: list[str] | None = None` — Frames such as `tests/test_auth.py:4`.
  - `traceback_text: str | None = None` — Raw pytest, traceback, linter, or `shellslim` output.
- Each frame is marked `[resolved]` or `[unresolved]`. Use `get_task_context(locations=..., traceback_text=...)` when you also want callers, tests, and a source excerpt.

---

## `docindex` tools

Default `max_tokens` is 800, hard cap 2000.

1. `resolve_library(name, ecosystem=None, repo_path=None)` — lockfile-pinned `library_id`.
2. `query_docs(library_id, query, kind="all", limit=4, max_tokens=800)` — BM25 excerpts.
3. `get_api_signature(library_id, symbol)` — exact signature and short docstring.
4. `list_libraries(repo_path=None)` — indexed libraries and session stats.

## `repomem` tools

Default `max_tokens` is 400–600.

1. `remember(kind, title, text, paths=[], symbols=[], tags=[], supersedes=None)`
2. `recall(query, paths=[], symbols=[], kinds=[], limit=5, max_tokens=400)`
3. `precheck(paths=[], symbols=[])` — active `gotcha` / `failed_attempt` records
4. `catalog(max_tokens=400)` — active titles grouped by kind
5. `audit(apply=False)` — stale paths/symbols, duplicates, repeated failures
6. `reflect(kind, title, text, paths=[], symbols=[], tags=[])` — filtered wrap-up note
7. `mine(transcripts_dir=None, write_ids=[])` — Cursor and Copilot transcript candidates
8. `resolve(id, status="superseded"|"obsolete", note=None)`
9. `memory_stats()`
10. `get_ticket_brief(ref)` — issue, PR, or local spec brief
11. `list_open_specs(query=None, limit=5)`

### `sessionattach`

Shared: `list_targets`, `attach_session`, `check_ready`, `detach_session`.

Chrome: `chrome_snapshot`, `chrome_click`, `chrome_fill`, `chrome_console`, `chrome_network`.

tmux: `tmux_capture`, `tmux_send`.

Database: `db_schemas`, `db_query` (read-only).

Debugger: `dap_threads`, `dap_stack`, `dap_variables`, `dap_evaluate` (inspect-only).

## `localcache` tools

Default `max_tokens` is 800, hard cap 2000.

1. `cache_put(text, source, path=None, session_id=None, task_id=None)` — store text, return handle, tokens, and summary.
2. `cache_get(handle, from_line=None, max_tokens=800)` — token-bounded slice. Stale path-keyed entries include a `[STALE]` banner.
3. `cache_peek(handle)` — metadata and summary without the body.
4. `cache_list(session_id=None, task_id=None)` — handles for restore after compaction.
5. `cache_invalidate(path=None)` — drop one path, or drop stale path-keyed entries when `path` is omitted.
6. `cache_stats()` — hits, misses, tokens stored versus tokens returned.

---

## Example Agent Call Trace

```text
1. Agent calls search_code(query="bearer token verification", path_prefix="src/auth/", limit=5)
   -> Returns src/auth/service.py:9-11 (AuthService.authenticate) and src/auth/tokens.py:4-6 (verify_token)
2. Agent calls get_symbol_source(name="verify_token", rel_path="src/auth/tokens.py")
   -> Reads only that function's source. If marked [DIRTY], checks the working copy instead.
3. Agent calls get_dependencies(target="src/auth/tokens.py", direction="downstream", depth=1)
   -> Sees src/auth/service.py:3 imports src/auth/tokens.py
4. Agent calls get_file_outline(rel_path="src/auth/service.py")
   -> Inspects class methods & line spans before opening only the needed range in the editor.
```
