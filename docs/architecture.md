# Architecture

This workspace is a local-first AI coding-agent suite. `repoloop` remains the read-only code-intelligence core, designed around **LanceDB's immutable columnar `.lance` storage format** to deliver fast hybrid code search, zero-daemon workstation setup, cross-machine sharing, and safe incremental indexing.

The companion tools sit beside it and keep their own storage:

| Tool            | Trust boundary                          | Storage                                          |
| :-------------- | :-------------------------------------- | :----------------------------------------------- |
| `repoloop`     | Read-only MCP                           | LanceDB index, Mode A/B sync                     |
| `shellslim`     | CLI / Cursor hook                       | `~/.cache/shellslim/` logs and telemetry         |
| `docindex`      | Read-only MCP + CLI sync                | `~/.cache/docindex/registry.sqlite`              |
| `repomem`       | Read/write MCP                          | `.repomem/events.jsonl` plus `~/.cache/repomem/` |
| `sessionattach` | Attach MCP to live local sessions       | `~/.cache/sessionattach/` telemetry              |
| `localcache`    | Read/write MCP for spilled tool outputs | `~/.cache/localcache/` blobs and SQLite index    |

See [Companion tools](./companion-tools.md) for commands and MCP surfaces.

---

## Mode A vs. Mode B Decision Guide

| Criterion                | Mode A: Direct Object Storage                                     | Mode B: Portable Snapshot Archive                                          |
| :----------------------- | :---------------------------------------------------------------- | :------------------------------------------------------------------------- |
| **Transport**            | Native LanceDB over `s3://`, `gs://`, `az://`                     | `.lance.tar.zst[.age]` + `latest.json` downloaded to `~/.cache/repoloop/` |
| **Recommended backends** | AWS S3, Cloudflare R2, GCS, MinIO                                 | NAS / SMB, Dropbox, Google Drive, GitHub Releases, offline S3              |
| **Monorepo scalability** | Range-reads only required index/data fragments — no full download | Pulls compacted archive once per SHA; local SSD queries take <10ms         |
| **Offline usage**        | Degrades to local cache if present                                | 100% offline once pulled                                                   |
| **Concurrent readers**   | Pin exact table versions via latest `meta` row                    | Local extracted `<sha>.lance/` directory per commit                        |

---

## Why LanceDB Scales to Large Monorepos

1. **Columnar Arrow layout:** Metadata filters (`rel_path`, `language`, `kind`) and scalar lookups read only projected columns without deserializing vector blobs.
2. **Built-in hybrid search:** Native inverted FTS (BM25) + vector ANN + `RRFReranker(K=60)` execute inside LanceDB with SQL pre-filtering (`prefilter=True`) — eliminating separate SQLite + vector DB synchronization.
3. **Immutable fragment versioning:** Every mutation creates a new Lance table version without mutating prior fragments in place.

---

## Cross-Table Consistency via `meta` Version Pinning

LanceDB transactions are atomic **per table**, not across multiple tables simultaneously. To guarantee readers never observe half-written updates (e.g., `chunks` updated while `symbols` is still mid-write during CI):

1. `builder.py` updates `files`, `symbols`, `edges`, and `chunks`.
2. `indexing.py` builds/refreshes scalar, FTS, and adaptive ANN indexes.
3. `maintenance.py` compacts fragments with `table.optimize(...)`.
4. **Last step:** `builder.py` reads the post-write `.version` of all 4 data tables and appends a single commit row to the append-only `meta` table recording `files_table_version`, `symbols_table_version`, `edges_table_version`, and `chunks_table_version`.
5. `QueryEngine` reads the latest `meta` row and calls `table.checkout(version)` on every data table. Even if a concurrent CI write fails mid-flight, readers remain pinned to the last complete snapshot.

---

## Incremental Builds & `content_hash` Vector Reuse

During an incremental `repoloop build`:

1. `builder.py` compares current discovered `(rel_path, sha256)` against the `files` table to partition files into `added`, `modified`, `deleted`, and `unchanged`.
2. Only `added ∪ modified` files are re-parsed and chunked.
3. **Before** executing batched `table.delete("rel_path IN (...)")`, the builder fetches existing `(content_hash, vector)` pairs for all hashes present in the newly parsed chunks.
4. Any moved/renamed file or unchanged function inside an edited file reuses its existing vector directly — calling the embedding provider only for genuinely unseen `content_hash` chunks.
5. If `schema_version`, `chunker_version`, `embedding_model`, or `embedding_dims` changed relative to `meta`, the builder automatically triggers a clean `--full` overwrite build.

---

## Adaptive ANN Indexing

`storage/indexing.py` automatically selects vector indexing based on row count in `chunks`:

- **`< 5,000` chunks:** Exact flat cosine scan (100% recall, <10ms, zero ANN training overhead).
- **`5,000 – 100,000` chunks:** `IVF_HNSW_SQ` (`distance_type="cosine"`, `num_partitions = max(16, int(sqrt(N)))`).
- **`> 100,000` chunks:** `IVF_PQ` (`distance_type="cosine"`, `num_partitions = max(16, int(sqrt(N)))`, `num_sub_vectors ≈ dims // 16`).

---

## Git Staleness Transparency

Every query checks the local working tree (`git rev-parse HEAD`, `git rev-list --left-right --count`, `git status --porcelain -z -uall`) against `meta.commit_sha`:

- Responses always include an index status banner (`synced`, `dirty`, `stale`, `diverged`).
- Returned hits whose `rel_path` is locally modified, untracked, or deleted are tagged `[DIRTY]` so AI coding agents know to inspect the working tree file directly.

---

## Suite data flow

1. Agents navigate code with `repoloop`.
2. Tests, linters, git, and package-manager commands run through `shellslim`, which keeps `file:line` frames and spills full logs.
3. Failure frames map back into `repoloop` with `map_locations` or `get_task_context(locations=...)`.
4. Third-party APIs resolve through `docindex` against the lockfile-pinned version.
5. `repomem` stores decisions, gotchas, and failed attempts. Optional `memory_file = ".repomem/events.jsonl"` lets `repoloop` attach matching notes during `get_task_context` and `get_change_impact`.
6. `sessionattach` binds the agent to an already-running Chrome, tmux, database proxy, or debug adapter. Runtime `file:line` frames map back into `repoloop` the same way `shellslim` failures do.
7. `localcache` stores large tool outputs on disk. Later turns keep a short handle in the prompt and fetch only the slice needed now.
