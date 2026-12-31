# localcache

Store large tool outputs on disk and keep short handles in the agent prompt. Later turns fetch only the slice needed now.

```bash
uv run --package repoloop-cache localcache mcp
uv run --package repoloop-cache localcache stats --session
```

MCP flow: `cache_put` → keep the handle → `cache_get` a bounded slice. After compaction, `cache_list` then `cache_get`. The cache is `~/.cache/localcache/`. Override it with `LOCALCACHE_CACHE_DIR`.
