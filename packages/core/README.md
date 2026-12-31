# repoloop-core

Shared, zero-heavy-dependency helpers for the repoloop monorepo tools:

- token estimation and budget truncation
- SQLite session telemetry
- `stats --session` formatting
- `suite-stats --session` across repoloop, shellslim, docindex, repomem, sessionattach, and localcache

This package must stay free of LanceDB, PyArrow, Tree-sitter, and FastEmbed so CLI hooks can import it with fast startup.
