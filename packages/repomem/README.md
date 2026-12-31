# repomem

Git-tracked project memory plus compact ticket and spec briefs.

```bash
uv run --package repoloop-mem repomem add --kind gotcha --title "Dirty files" --text "Read the working tree." --path AGENTS.md
uv run --package repoloop-mem repomem search "dirty"
uv run --package repoloop-mem repomem precheck --path AGENTS.md
uv run --package repoloop-mem repomem catalog
uv run --package repoloop-mem repomem audit
uv run --package repoloop-mem repomem reflect --kind gotcha --title "Dirty files" --text "Read the working tree when a file is dirty."
uv run --package repoloop-mem repomem mine
uv run --package repoloop-mem repomem brief docs/configuration.md
uv run --package repoloop-mem repomem mcp --repo .
```

The source of truth is `.repomem/events.jsonl`. The derived FTS index lives under `~/.cache/repomem/`. `catalog` lists active titles. `audit` reports stale or duplicate notes. `reflect` writes filtered wrap-up notes. `mine` proposes candidates from Cursor, Copilot, Claude Code, Antigravity, and Codex transcripts.
