# Runbook 07: Secret Leak in Index Incident

## Purpose & Trigger

**TIME-CRITICAL.** Execute immediately if a secret, credential, API key, private key, or sensitive file was accidentally indexed into `chunks`, `files`, `symbols`, or `edges`. Also check companion stores: `shellslim` spilled logs, the `docindex` SQLite cache, and `.repomem/events.jsonl`.

## Prerequisites

- Security/owner authorization to rotate credentials and delete remote storage objects/versions.
- Write/delete permissions on remote S3/R2/GCS bucket, NAS share, or GitHub Releases.

## Step-by-Step Procedure

1. **Immediately rotate/revoke all exposed credentials.** Treat any secret that reached shared storage or CI logs as compromised.
2. **Prevent re-ingestion:**
   - Remove the sensitive file from Git (and scrub Git history if needed).
   - Add its path/pattern to `.repoloop.toml` `[discovery].extra_excludes` and (if general) `MANDATORY_DENYLIST_PATTERNS` in `packages/repoloop/src/repoloop/discovery.py`.
   - If the secret appeared in command output, delete matching files under `~/.cache/shellslim/logs/`.
   - If it was written into project memory, append a `resolve` event and remove the secret text from any copied notes. Do not rewrite history of `.repomem/events.jsonl` unless required by your incident process.
   - If third-party docs are unrelated, leave `docindex` alone; if a private package README contained the secret, delete `~/.cache/docindex/` and resync after the source is cleaned.
3. **Purge ALL copies INCLUDING LanceDB time-travel history:**

   > **WARNING:** Running `table.delete(...)` alone is **NOT sufficient** in LanceDB because deleted rows remain readable in historical table versions!
   - **Mode A (Direct Object Storage — Option 1: Full Clean Wipe, Recommended):**
     1. Delete the entire remote `db/` prefix (`aws s3 rm --recursive s3://bucket/repoloop/<repo>/db/`).
     2. If bucket object versioning is enabled, **permanently delete all non-current object versions and delete markers** under that prefix.
     3. Run a clean rebuild:
        ```bash
        repoloop build --dry-run-discovery   # confirm sensitive file is excluded
        repoloop build --full
        ```
   - **Mode A (Option 2: Targeted Purge + Immediate History Prune):**
     ```bash
     repoloop purge path/to/leaked_file.py
     ```
     (`purge` deletes matching rows across `files`, `symbols`, `edges`, `chunks`, runs `optimize(cleanup_older_than=0d, delete_unverified=True)` across all tables including `meta`, and appends a clean commit. You must STILL purge S3 bucket object versions if versioning is enabled.)
   - **Mode B (Snapshot Archives):**
     1. Delete **every** affected `<sha>.lance.tar.zst[.age]` archive from NAS / S3 (including S3 object versions) / GitHub Releases.
     2. Run a clean rebuild & push:
        ```bash
        repoloop build --dry-run-discovery
        repoloop build --full
        repoloop push
        ```
     3. Instruct all developer workstations to wipe local caches:
        ```bash
        repoloop cache clean --all
        repoloop pull --force
        ```

## Verification

1. Run a targeted query for the leaked path and secret token pattern:
   ```bash
   repoloop query "<leaked-filename-or-non-secret-marker>" --fts-only
   ```
   Confirm 0 matches.
2. Verify no old Lance table versions remain referencing the leaked rows (`repoloop stats` and `repoloop doctor --verify-tables`).
3. Confirm remote bucket/share contains no pre-incident archives or non-current S3 versions.
4. Confirm `~/.cache/shellslim/logs/`, `~/.cache/docindex/`, and `.repomem/events.jsonl` no longer contain the leaked secret.

## Rollback / Escalation

- Do **not** roll back to pre-purge snapshots. Escalate to your security team if external unauthorized reads of the bucket/release may have occurred.
