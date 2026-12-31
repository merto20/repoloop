# Coding-task eval

This folder measures whether `repoloop` helps on real coding tasks. Latency benchmarks and the fixture stack test do not count as this result.

## What it runs

Three pinned public repos, covering Python, TypeScript, and Go:

- `pallets/markupsafe`
- `unjs/ufo`
- `gorilla/mux`

Ten tasks cover finding a symbol, explaining a call path, fixing a failing test, changing a function with callers, and looking up a lockfile-pinned API.

Each task runs twice:

1. **Suite:** `get_repo_map` → `get_task_context` → `get_symbol_source` → `get_change_impact`, plus `map_locations` after a failing test and `docindex` for the API lookup.
2. **Baseline:** `rg` plus full-file reads, which is the built-in agent fallback.

Scores: time to the gold file, tokens loaded, gold file/symbol hit, correct edit or mapped failure, stale-index miss after a new commit, and suite fallback to grep.

## Run

```bash
uv run python eval/run_eval.py
uv run python eval/companions.py
```

Use `--embedder hash` for a fast offline run. The default uses FastEmbed when it is installed.

Core-loop results land in `eval/results/latest.json` and `eval/results/latest.md`. Companion default decisions land in `eval/results/companions.md`. The companion eval also checks a two-pass `repomem` fixture: the first lookup misses a source-invisible gotcha, the second lookup recovers it from catalog/MEMORY injection, and `audit` detects a stale path.
