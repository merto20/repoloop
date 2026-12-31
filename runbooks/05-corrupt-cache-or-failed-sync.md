# Runbook 05: Corrupt Cache or Failed Sync

## Purpose & Trigger

Use this runbook on SHA-256 checksum mismatch, corrupt `.lance` manifest in `~/.cache/repoloop/`, stuck `.cache.lock` file, or an interrupted CI write. Companion caches can be rebuilt independently: delete `~/.cache/docindex/`, `~/.cache/repomem/`, or `~/.cache/shellslim/` only when those tools fail, then resync.

## Prerequisites

- CLI access to `repoloop`.
- Write permissions to remote storage only if rolling back a bad remote snapshot.

## Step-by-Step Procedure

1. **Diagnose table health:**
   ```bash
   repoloop doctor --verify-tables --test-remote
   ```
2. **Mode B — Local workstation cache corruption or stuck lockfile:**
   - Stop any running `repoloop mcp` processes.
   - Clean the affected repository's local cache and force a fresh pull:
     ```bash
     repoloop cache clean --repo <repo_id>
     repoloop pull --force
     ```
3. **Mode B — Bad remote snapshot in `latest.json`:**
   - Verify prior snapshot archives exist under `<store-root>/<repo_id>/snapshots/`.
   - Restore the previous known-good `latest.json` (or rebuild from the prior verified commit and run `repoloop push`).
   - Instruct workstations to run `repoloop pull --force`.
4. **Mode A — Interrupted CI write or bad remote commit:**
   - Because `meta` pins consistent table versions, roll back all tables and `meta` atomically to the previous verified snapshot without re-indexing:
     ```bash
     repoloop rollback --to <prev_snapshot_id_or_commit_sha>
     ```
5. **Fix the root cause** (disk space, network timeout, IAM policy), then trigger a clean `repoloop build --full` when ready.
6. **Companion caches (only if those tools fail):**
   - `docindex`: remove `~/.cache/docindex/` and run `docindex sync --repo .`
   - `repomem`: keep `.repomem/events.jsonl`; delete `~/.cache/repomem/` so the FTS index rebuilds on next use
   - `shellslim`: old spilled logs in `~/.cache/shellslim/logs/` can be deleted; they are not required for later commands

## Verification

```bash
repoloop doctor --verify-tables --test-remote
repoloop stats
uv run --package repoloop-docs docindex list
uv run --package repoloop-mem repomem --repo . stats
```

Confirm exit code `0`, valid pinned versions across all 5 tables, and clean query execution.

## Rollback / Escalation

- If remote Mode A storage manifests are unrecoverable, delete the remote `db/` prefix and perform a clean `repoloop build --full`.
