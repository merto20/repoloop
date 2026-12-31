# Schema & Storage Modes

This document covers the `repoloop` LanceDB schema and Mode A/B sync layout. Companion tools use separate stores: `shellslim`, `docindex`, `sessionattach`, and `localcache` keep caches under `~/.cache/`, and `repomem` keeps git-tracked `.repomem/events.jsonl` plus a derived FTS index. See [Companion tools](./companion-tools.md).

## PyArrow Table Schemas (`schema_version = 1`)

Because LanceDB has no foreign-key cascades, every table stores repo-relative POSIX paths (`rel_path`, or `from_path`/`to_path` in `edges`) directly so incremental deletes (`rel_path IN (...)`) and prefix filters (`rel_path LIKE 'src/%'`) are single-table operations.

### 1. `meta` (Append-Only Commit Log)

| Column                  | PyArrow Type            | Nullable | Purpose                                           |
| :---------------------- | :---------------------- | :------- | :------------------------------------------------ |
| `snapshot_id`           | `string`                | No       | Unique snapshot identifier (`<sha12>-<hex8>`)     |
| `schema_version`        | `int32`                 | No       | Current schema version (`1`)                      |
| `repo_id`               | `string`                | No       | Canonical filesystem-safe repo identifier         |
| `repo_url`              | `string`                | No       | Git origin URL (empty string if local-only)       |
| `commit_sha`            | `string`                | No       | Indexed git commit SHA                            |
| `branch`                | `string`                | No       | Indexed git branch name                           |
| `built_at_utc`          | `timestamp[us, tz=UTC]` | No       | Build completion timestamp                        |
| `embedding_provider`    | `string`                | No       | `fastembed`, `ollama`, `openai_compat`, or `hash` |
| `embedding_model`       | `string`                | No       | Model identifier verified by `doctor`             |
| `embedding_dims`        | `int32`                 | No       | Vector dimensionality `D`                         |
| `chunker_version`       | `string`                | No       | Chunker algorithm version (`"1"`)                 |
| `index_tool_version`    | `string`                | No       | `repoloop` package version                       |
| `files_table_version`   | `int64`                 | No       | Pinned Lance version of `files`                   |
| `symbols_table_version` | `int64`                 | No       | Pinned Lance version of `symbols`                 |
| `edges_table_version`   | `int64`                 | No       | Pinned Lance version of `edges`                   |
| `chunks_table_version`  | `int64`                 | No       | Pinned Lance version of `chunks`                  |

### 2. `files`

| Column       | PyArrow Type | Index    |
| :----------- | :----------- | :------- |
| `rel_path`   | `string`     | `BTree`  |
| `language`   | `string`     | `Bitmap` |
| `sha256`     | `string`     | —        |
| `size_bytes` | `int64`      | —        |
| `line_count` | `int32`      | —        |

### 3. `symbols`

| Column           | PyArrow Type | Nullable | Index                                                                     |
| :--------------- | :----------- | :------- | :------------------------------------------------------------------------ |
| `symbol_id`      | `string`     | No       | —                                                                         |
| `rel_path`       | `string`     | No       | `BTree`                                                                   |
| `language`       | `string`     | No       | `Bitmap`                                                                  |
| `name`           | `string`     | No       | `BTree` + `FTS(with_position=False)`                                      |
| `qualified_name` | `string`     | No       | `BTree`                                                                   |
| `kind`           | `string`     | No       | `Bitmap` (`class`, `function`, `method`, `interface`, `type`, `constant`) |
| `signature`      | `string`     | No       | —                                                                         |
| `docstring`      | `string`     | Yes      | —                                                                         |
| `parent_symbol`  | `string`     | Yes      | —                                                                         |
| `start_line`     | `int32`      | No       | —                                                                         |
| `end_line`       | `int32`      | No       | —                                                                         |

### 4. `edges`

| Column        | PyArrow Type | Nullable | Index                                                |
| :------------ | :----------- | :------- | :--------------------------------------------------- |
| `edge_id`     | `string`     | No       | —                                                    |
| `from_path`   | `string`     | No       | `BTree`                                              |
| `from_symbol` | `string`     | Yes      | —                                                    |
| `to_target`   | `string`     | No       | `BTree`                                              |
| `to_path`     | `string`     | Yes      | `BTree`                                              |
| `kind`        | `string`     | No       | `Bitmap` (`imports`, `calls`, `inherits`, `exports`) |
| `line`        | `int32`      | No       | —                                                    |

### 5. `chunks`

| Column         | PyArrow Type                  | Nullable | Index                                                |
| :------------- | :---------------------------- | :------- | :--------------------------------------------------- |
| `chunk_id`     | `string`                      | No       | —                                                    |
| `rel_path`     | `string`                      | No       | `BTree`                                              |
| `language`     | `string`                      | No       | `Bitmap`                                             |
| `symbol_name`  | `string`                      | Yes      | —                                                    |
| `kind`         | `string`                      | No       | `Bitmap`                                             |
| `start_line`   | `int32`                       | No       | —                                                    |
| `end_line`     | `int32`                       | No       | —                                                    |
| `content_hash` | `string`                      | No       | `BTree`                                              |
| `text`         | `string`                      | No       | `FTS(with_position=False)`                           |
| `vector`       | `fixed_size_list<float32>[D]` | No       | Adaptive (`flat` / `IVF_HNSW_SQ` / `IVF_PQ`, cosine) |

---

## Mode A: Direct Object Storage Layout

```text
s3://<bucket>/repoloop/<repo_id>/db/
├── meta.lance/
├── files.lance/
├── symbols.lance/
├── edges.lance/
└── chunks.lance/
```

---

## Mode B: Portable Snapshot Archive Layout

```text
<store-root>/<repo_id>/
├── latest.json
└── snapshots/
    ├── <commit_sha_1>.lance.tar.zst       # or .lance.tar.zst.age when encrypted
    └── <commit_sha_2>.lance.tar.zst
```

### `latest.json` Schema

```json
{
  "manifest_version": 1,
  "repo_id": "acme-repoloop",
  "commit_sha": "0123456789abcdef...",
  "branch": "main",
  "built_at_utc": "2026-12-22T14:00:00Z",
  "schema_version": 1,
  "chunker_version": "1",
  "embedding_provider": "fastembed",
  "embedding_model": "BAAI/bge-small-en-v1.5",
  "embedding_dims": 384,
  "chunk_count": 4820,
  "table_versions": {
    "files": 3,
    "symbols": 7,
    "edges": 5,
    "chunks": 6
  },
  "artifact": {
    "path": "snapshots/0123456789abcdef.lance.tar.zst",
    "encrypted": false,
    "compressed_bytes": 3849201,
    "uncompressed_bytes": 12049102,
    "compressed_sha256": "...",
    "uncompressed_sha256": "..."
  }
}
```

### Packaging Rules & Why Live SMB/Dropbox Mounts Are Forbidden

- Before packaging, `push_snapshot()` runs `optimize(cleanup_older_than=0d, delete_unverified=True)` so archives contain a single compacted version with zero dead fragments.
- Tar archives are deterministic (PAX format, sorted relative paths, `uid=0`, `gid=0`, `mtime=0`).
- Extraction strictly verifies both compressed and uncompressed SHA-256 checksums and rejects any tar member containing `..`, absolute paths, symlinks, hardlinks, or special device files.
- **Never point `lancedb.connect()` at a live directory inside SMB/CIFS, Dropbox, OneDrive, Google Drive, or iCloud Drive.** Cloud sync daemons reorder file uploads and create conflicted copies inside `_versions/` and `_transactions/`, corrupting Lance manifests. Always exchange immutable `.lance.tar.zst` archives over Mode B and extract to local SSD under `~/.cache/repoloop/`.
