# Runbook 06: Embedding Model or Schema Migration

## Purpose & Trigger

Use this runbook whenever upgrading `schema_version`, changing `chunker_version`, or switching `embedding_model` / `embedding_dims` (PyArrow `fixed_size_list<float32>[D]` cannot mix dimensions within the same `chunks` table). This migration is `repoloop`-only. `shellslim`, `docindex`, and `repomem` do not use Lance embeddings.

## Prerequisites

- Write access to remote storage (Mode A or Mode B).
- Communication plan with developers if changing local query embedding models.

## Step-by-Step Procedure

1. **Never append vectors of a different dimension into an existing `chunks` table.**
2. **Update `.repoloop.toml`** with the new `[embeddings]` provider, model, and dimensions.
3. **Mode A (Zero-Downtime Prefix Cutover — Recommended):**
   - Point the new build at a versioned prefix (e.g. `s3://bucket/repoloop/<repo>/db-v2/`):
     ```bash
     repoloop build --full --db-uri s3://bucket/repoloop/<repo>/db-v2/
     repoloop doctor --verify-tables --db-uri s3://bucket/repoloop/<repo>/db-v2/
     ```
   - Update `.repoloop.toml` `storage.uri` to `db-v2/` and merge the PR.
   - Notify developers to update their local embedding model (or rely on automatic FTS-only fallback until updated).
   - After a grace period, delete the deprecated `db-v1/` prefix.
4. **Mode B (Snapshot Channel Cutover):**
   - Run a clean full build and push:
     ```bash
     repoloop build --full
     repoloop push
     ```
   - Coordinate CLI / local model updates across workstations; `repoloop doctor` will explicitly flag any workstation whose local model differs from `meta.embedding_model`.

## Verification

```bash
repoloop doctor --verify-tables --test-remote
repoloop query "<benchmark-query>" --limit 5
```

Confirm `Embedding Model` in `repoloop status` shows the new provider, model, and dimensions, and `search_code` runs in `hybrid` mode (not `fts_only`).

## Rollback / Escalation

- **Mode A:** Revert `.repoloop.toml` `storage.uri` back to `db-v1/` (zero re-indexing needed while `db-v1/` remains intact).
- **Mode B:** Restore the prior `latest.json` pointing to the previous schema/model snapshot and revert `.repoloop.toml`.
