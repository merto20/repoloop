# Configuration Reference

## Precedence Order

Configuration values resolve in descending priority:

1. **CLI flags** (`--repo`, `--db-uri`, `--config`, etc.)
2. **`REPOLOOP_*` environment variables**
3. **Repository config:** `<repo-root>/.repoloop.toml`
4. **User global config:** `~/.config/repoloop/config.toml`
5. **Built-in defaults**

---

## Full `.repoloop.toml` Reference

```toml
repo_id = "acme-myservice"
mode = "snapshot" # "direct" (Mode A) or "snapshot" (Mode B)
log_level = "INFO"
memory_file = ".repomem/events.jsonl" # Optional read-only project memory

[storage]
uri = "/Volumes/nas/repoloop"
adapter = "auto" # "auto", "fs", "s3", "gh_release", "direct"
aws_endpoint_url = "" # Optional: Cloudflare R2 or MinIO endpoint
aws_region = "us-east-1"
read_consistency_interval_secs = 30
gh_release_tag_prefix = "repoloop"

[storage.storage_options]
# Passed directly through to lancedb.connect(..., storage_options=...)
# allow_http = "true"

[encryption]
enabled = false
age_recipients = []
age_identity_file = "~/.config/repoloop/age.key"

[embeddings]
provider = "fastembed" # "fastembed", "ollama", "openai_compat", "hash", "none"
model = "BAAI/bge-small-en-v1.5"
dims = 384
batch_size = 64
base_url = "" # Optional override for ollama / openai_compat
timeout_secs = 30.0

[discovery]
include_untracked = false
max_file_bytes = 524288
extra_excludes = ["generated/**", "vendor/**"]

[chunking]
max_chunk_tokens = 500
overlap_lines = 15

[mcp]
default_max_tokens = 500
hard_max_tokens = 2000
default_detail = "minimal" # "minimal", "signature", "full"
tokenizer = "auto" # offline estimate, or "cl100k_base" / "o200k_base"
telemetry = false # opt in to local MCP session counters
# input_usd_per_million = 3.0 # optional example rate for stats --session
session_ttl_secs = 3600 # idle timeout for opt-in session dedup

[indexing]
ann_flat_threshold = 5000
ann_pq_threshold = 100000
cleanup_older_than_days = 7

[cache]
dir = "~/.cache/repoloop"
max_snapshots = 3
sync_timeout_secs = 3.0
```

---

Use `repoloop init` to write a local `.repoloop.toml`, MCP configs, and the first full index. Use `repoloop ensure` to create a missing local index or catch it up to git HEAD. `repoloop mcp` runs the same refresh before stdio starts unless `--no-ensure` is set. Mode A `ensure` updates the local staging directory and does not write the remote URI.

The `[mcp]` limits apply to tool response text only. Both must be positive; the hard
limit also caps the default. `auto` estimates one token per three ASCII characters
and one per non-ASCII UTF-8 byte. MCP does not tell the server which model is in use.
For a matching tokenizer, install `repoloop[tokens]` (`uv sync --extra tokens` in
this checkout) and choose a named encoding. `tiktoken` may download its vocabulary
on first use; if unavailable, the server logs a warning and uses the offline estimate.

## Environment Variables

| Variable                              | Maps To                                       |
| :------------------------------------ | :-------------------------------------------- |
| `REPOLOOP_REPO_ID`                   | `repo_id`                                     |
| `REPOLOOP_MODE`                      | `mode` (`direct` \| `snapshot`)               |
| `REPOLOOP_LOCAL_DB_PATH`             | `local_db_path`                               |
| `REPOLOOP_LOG_LEVEL`                 | `log_level`                                   |
| `REPOLOOP_MCP_DEFAULT_MAX_TOKENS`    | `mcp.default_max_tokens`                      |
| `REPOLOOP_MCP_HARD_MAX_TOKENS`       | `mcp.hard_max_tokens`                         |
| `REPOLOOP_MCP_DEFAULT_DETAIL`        | `mcp.default_detail`                          |
| `REPOLOOP_MCP_TOKENIZER`             | `mcp.tokenizer`                               |
| `REPOLOOP_MCP_TELEMETRY`             | `mcp.telemetry`                               |
| `REPOLOOP_MCP_INPUT_USD_PER_MILLION` | `mcp.input_usd_per_million`                   |
| `REPOLOOP_MCP_SESSION_TTL_SECS`      | `mcp.session_ttl_secs`                        |
| `REPOLOOP_STORAGE_URI`               | `storage.uri`                                 |
| `REPOLOOP_STORAGE_ADAPTER`           | `storage.adapter`                             |
| `REPOLOOP_AWS_ENDPOINT_URL`          | `storage.aws_endpoint_url`                    |
| `REPOLOOP_AWS_REGION`                | `storage.aws_region`                          |
| `REPOLOOP_STORAGE_OPT_<KEY>`         | `storage.storage_options[<key>]`              |
| `REPOLOOP_ENCRYPTION_ENABLED`        | `encryption.enabled`                          |
| `REPOLOOP_AGE_RECIPIENTS`            | `encryption.age_recipients` (comma-separated) |
| `REPOLOOP_AGE_IDENTITY_FILE`         | `encryption.age_identity_file`                |
| `REPOLOOP_EMBEDDING_PROVIDER`        | `embeddings.provider`                         |
| `REPOLOOP_EMBEDDING_MODEL`           | `embeddings.model`                            |
| `REPOLOOP_EMBEDDING_DIMS`            | `embeddings.dims`                             |
| `REPOLOOP_EMBEDDING_BASE_URL`        | `embeddings.base_url`                         |
| `REPOLOOP_EMBEDDING_API_KEY`         | `embeddings.api_key`                          |
| `REPOLOOP_CACHE_DIR`                 | `cache.dir`                                   |
| `REPOLOOP_CACHE_MAX_SNAPSHOTS`       | `cache.max_snapshots`                         |
| `REPOLOOP_SYNC_TIMEOUT_SECS`         | `cache.sync_timeout_secs`                     |

## Companion tool caches

These variables are independent of `.repoloop.toml`:

| Variable                      | Default                  | Used by                                                          |
| :---------------------------- | :----------------------- | :--------------------------------------------------------------- |
| `SHELLSLIM_CACHE_DIR`         | `~/.cache/shellslim`     | spilled logs and telemetry                                       |
| `DOCINDEX_CACHE_DIR`          | `~/.cache/docindex`      | `registry.sqlite`                                                |
| `REPOMEM_CACHE_DIR`           | `~/.cache/repomem`       | derived FTS index; source of truth stays `.repomem/events.jsonl` |
| `SESSIONATTACH_CACHE_DIR`     | `~/.cache/sessionattach` | attach telemetry                                                 |
| `LOCALCACHE_CACHE_DIR`        | `~/.cache/localcache`    | spilled tool-output blobs, SQLite index, and telemetry           |
| `LOCALCACHE_SESSION_TTL_SECS` | `3600`                   | idle timeout for localcache handles                              |

Optional `memory_file = ".repomem/events.jsonl"` in `.repoloop.toml` lets `repoloop` read matching memories. `repomem` remains the only writer.

---

## Storage Backend Examples

### AWS S3 (Mode A — Direct)

```toml
mode = "direct"

[storage]
uri = "s3://my-org-indexes/repoloop/my-repo/db/"
aws_region = "us-east-1"
```

### Cloudflare R2 (Mode A — Direct)

```toml
mode = "direct"

[storage]
uri = "s3://repoloop-r2/my-repo/db/"
aws_endpoint_url = "https://<account-id>.r2.cloudflarestorage.com"
aws_region = "auto"
```

### MinIO (Mode A — Direct, Local HTTP)

```toml
mode = "direct"

[storage]
uri = "s3://repoloop-dev/my-repo/db/"
aws_endpoint_url = "http://localhost:9000"
aws_region = "us-east-1"

[storage.storage_options]
allow_http = "true"
```

### Google Cloud Storage (Mode A — Direct)

```toml
mode = "direct"

[storage]
uri = "gs://my-gcs-bucket/repoloop/my-repo/db/"
```

### GitHub Releases (Mode B — Snapshot Archive)

```toml
mode = "snapshot"

[storage]
uri = "gh://my-org/my-repo"
adapter = "gh_release"
gh_release_tag_prefix = "repoloop"
```

Set `GITHUB_TOKEN` or `GH_TOKEN` in the environment.

### NAS / SMB / Dropbox Shared Folder (Mode B — Snapshot Archive)

```toml
mode = "snapshot"

[storage]
uri = "/Volumes/TeamNAS/repoloop-snapshots"
adapter = "fs"

[encryption]
enabled = true
age_recipients = ["age1..."]
age_identity_file = "~/.config/repoloop/age.key"
```
