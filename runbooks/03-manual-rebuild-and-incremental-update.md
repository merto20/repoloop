# Runbook 03: Manual Rebuild & Incremental Update

## Purpose & Trigger

Use this runbook to manually refresh a local or remote LanceDB index after local branch work, CI outage, or configuration changes. For ordinary local catch-up, run `repoloop ensure` (also invoked automatically by `repoloop mcp`). Companion caches are separate: rebuild `repoloop` first, then resync `docindex` if lockfiles changed.

## Prerequisites

- Repository checked out at the desired commit.
- Write credentials available if targeting Mode A remote storage or pushing Mode B archives.

## Step-by-Step Procedure

1. **Catch up to HEAD (default):**
   ```bash
   repoloop ensure
   ```
   Creates a missing index, incrementally updates when HEAD moved, and skips rebuild when the index already matches HEAD. A dirty tree with matching HEAD is left unchanged so MCP can read working-copy files live.
2. **Incremental update (fast, reuses `content_hash` vectors):**
   ```bash
   repoloop build
   ```
   Review the printed summary (`files: added/modified/deleted/unchanged` and `embeddings: computed vs reused`).
3. **Clean full rebuild (when changing chunking/excludes or recovering from drift):**
   ```bash
   repoloop build --full
   ```
4. **Compact fragments (especially after many incremental runs):**
   ```bash
   repoloop optimize --cleanup-older-than 7d
   ```
5. **Publish:**
   - **Mode A:** Already written directly to remote URI during `repoloop build`. Verify the new `meta` commit SHA with `repoloop status`.
   - **Mode B:** Run `repoloop push` (automatically runs `optimize(0d)` before packing `.lance.tar.zst` and flipping `latest.json` atomically).

## Verification

```bash
repoloop doctor --verify-tables
repoloop stats
repoloop query "<known-symbol-or-concept>" --limit 5
uv run --package repoloop-docs docindex sync --repo .
```

## Rollback / Escalation

- If a bad build was published, immediately run `repoloop rollback --to <previous_commit_sha>` (Mode A) or republish the prior manifest (Mode B). See **Runbook 05**.
