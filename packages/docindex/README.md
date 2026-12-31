# docindex

Local Context7 for AI coding agents. Indexes exact installed-version docs and API signatures from the current repo, then serves compact lookups over a stdio MCP server.

```bash
uv run --package repoloop-docs docindex sync --repo .
uv run --package repoloop-docs docindex query pypi:lancedb@0.20.1 "hybrid search"
uv run --package repoloop-docs docindex sig pypi:lancedb@0.20.1 "Table.search"
uv run --package repoloop-docs docindex mcp
```

The global cache lives in `~/.cache/docindex/registry.sqlite`. Override it with `DOCINDEX_CACHE_DIR`.
