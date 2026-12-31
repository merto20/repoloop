# shellslim

Compress verbose test, lint, typecheck, git, and package-manager output before it reaches an AI coding agent.

```bash
uv run --package repoloop-shell shellslim -- pytest -q
uv run --package repoloop-shell shellslim diff -- ruff check packages tests
uv run --package repoloop-shell shellslim stats --session
uv run --package repoloop-shell shellslim log <id>
```

Failed commands keep `exit_code` and `file:line` references. Truncated output is spilled to `~/.cache/shellslim/logs/`.
