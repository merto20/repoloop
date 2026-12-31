# sessionattach

Attach an AI coding agent to sessions you already prepared: Chrome, tmux, a local database proxy, or an inspect-only debug adapter.

```bash
uv run --package repoloop-attach sessionattach list
uv run --package repoloop-attach sessionattach mcp
uv run --package repoloop-attach sessionattach stats --session
```

Missing sessions fail with the start command. The tool never launches a blank browser, shell, database login, or debuggee, and detach leaves your process running.

Chrome attach needs the optional extra: `uv sync --package repoloop-attach --extra chrome`.
