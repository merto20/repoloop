# Runbook 04: Stale or Drifted Index Recovery

## Purpose & Trigger

Use this runbook when `index_status` or tool headers report `stale` / `diverged`, or when search misses recently merged changes. This applies to the `repoloop` LanceDB index. `docindex` and `repomem` use their own caches and do not follow Mode A/B snapshot sync.

## Prerequisites

- Access to the local Git repository and remote storage (read-only for workstation refresh; CI access if pipeline failed).

## Step-by-Step Procedure

1. **Inspect exact drift:**
   ```bash
   repoloop status
   ```
   Compare `Indexed Commit` vs `Local HEAD` and inspect `Dirty Local Files`.
2. **Refresh workstation view:**
   - **Mode A:** Inside your AI agent, call `index_status(refresh=true)` to reload the latest `meta` table version pins.
   - **Mode B:** Pull the latest snapshot into local cache:
     ```bash
     repoloop pull
     ```
3. **If remote index itself lags behind `origin/main`:**
   - Check GitHub Actions logs for `.github/workflows/index.yml` (look for concurrency waits, timeout, or credential expiration).
   - Re-trigger the workflow via `workflow_dispatch` (or run `repoloop build && repoloop push` manually per **Runbook 03**).
4. **If drift is solely from local uncommitted edits:**
   - No rebuild is required for day-to-day feature work — confirm dirty files appear with `[DIRTY]` warnings so agents read local working copies directly.

## Verification

```bash
repoloop status
uv run --package repoloop-docs docindex sync --repo .
```

Confirm `Indexed Commit` matches `origin/main` (or current `HEAD`) and `state` is `synced` (or `dirty` only for known local edits). Resync `docindex` if dependency lockfiles changed in the recovered commits.

## Rollback / Escalation

- If repeated CI builds fail due to schema/model mismatch, escalate to **Runbook 06**.
- If remote tables fail verification, escalate to **Runbook 05**.
