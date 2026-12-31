# repoloop

Local-first coding-agent kit. This repository is the OSS home for the suite.

## Phase 1 lock

- Public name: `repoloop`
- Every current `repoindex` identifier in the OSS tree becomes `repoloop`
- Source history stays in the private `merto20/repoindex` repo
- This repo stays private until dogfood memory is emptied and the rename lands
- Do not push the private dogfood history here

## Identifier mapping

| Current | OSS name |
| :--- | :--- |
| `repoindex` CLI, import, MCP server | `repoloop` |
| `repoindex-core` / `repoindex_core` | `repoloop-core` / `repoloop_core` |
| `.repoindex.toml` | `.repoloop.toml` |
| `.repoindex/` | `.repoloop/` |
| `REPOINDEX_*` env vars | `REPOLOOP_*` |
| `repoindex-workspace` | `repoloop` |

Companion CLI names stay `docindex`, `repomem`, `shellslim`, `sessionattach`, and `localcache` unless a later phase renames them. Their PyPI distribution names still need unique `repoloop-*` names because several current names are taken.

## PyPI check (2026-12-31)

Available: `repoloop`, `repoloop-core`, `repoloop-index`, `repoloop-docs`, `repoloop-mem`, `repoloop-shell`, `repoloop-attach`, `repoloop-cache`.

Taken: `repoindex`, `docindex`, `repomem`, `localcache`.
