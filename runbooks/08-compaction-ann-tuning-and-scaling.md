# Runbook 08: Compaction, ANN Tuning & Scaling

## Purpose & Trigger

Use this runbook when incremental builds accumulate too many small `.lance` fragments (slowing down S3 range reads), storage/archive size grows unexpectedly, or query recall/latency degrades on large monorepos. Compaction and ANN tuning apply only to `repoloop`. Companion SQLite caches stay small and do not need Lance optimize.

## Prerequisites

- CLI access to `repoloop`.
- Write access to target LanceDB URI for compaction/re-indexing.

## Step-by-Step Procedure

1. **Inspect current table & fragment health:**
   ```bash
   repoloop stats
   ```
   Check per-table `Rows`, `Fragments`, `Small Frags`, `Bytes`, and active `Indices`.
2. **Fix fragment bloat via compaction & version pruning:**
   - **Mode A (keep 7-day time-travel/rollback window):**
     ```bash
     repoloop optimize --cleanup-older-than 7d
     ```
   - **Mode B (compact to minimal archive footprint before pushing):**
     ```bash
     repoloop optimize --cleanup-older-than 0d --delete-unverified
     repoloop push --no-compact
     ```
3. **Review adaptive ANN strategy (`storage/indexing.py`):**
   - **`< 5,000` chunks:** Flat exact cosine scan (100% recall; zero ANN overhead).
   - **`5,000 – 100,000` chunks:** `IVF_HNSW_SQ` (`distance_type="cosine"`, `num_partitions = int(sqrt(N))`). Good balance of sub-30ms latency and high recall.
   - **`> 100,000` chunks:** `IVF_PQ` (`distance_type="cosine"`, `num_partitions = int(sqrt(N))`, `num_sub_vectors = dims // 16`) to minimize memory and S3 range-read transfer.
   - Adjust thresholds in `.repoloop.toml` under `[indexing]` (`ann_flat_threshold`, `ann_pq_threshold`) and run `repoloop build --full` to retrain ANN partitions cleanly.
4. **Reduce archive bloat (Mode B):**
   - Run `repoloop build --dry-run-discovery` to identify large generated, vendored, or test-fixture directories and add them to `[discovery].extra_excludes`.
   - Delete superseded `.lance.tar.zst` files from remote `snapshots/` beyond your desired retention count.
   - When compressed archives exceed ~200–500 MB and laptops spend too long downloading updates, **migrate from Mode B to Mode A (Direct S3/R2)** so workstations range-read only needed fragments on demand.

## Verification

```bash
repoloop stats
repoloop doctor --verify-tables
repoloop query "<representative-query>" --limit 8
```

Confirm `Small Frags` drops to `0` (or `1`), total bytes decrease, and query latency/recall meet expectations.

## Rollback / Escalation

- If an ANN retrain degrades recall, raise `indexing.ann_flat_threshold` or `indexing.ann_pq_threshold` in `.repoloop.toml` and rebuild with `repoloop build --full`.
