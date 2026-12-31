# Runbook 02: Onboarding a New Workstation

## Purpose & Trigger

Use this runbook when setting up `repoloop` on a new developer laptop or desktop. Local repos start with `repoloop init`. Shared Mode A/B indexes still use `pull` or remote `doctor`.

## Prerequisites

- Python 3.12+ and `uv` installed.
- This monorepo checked out, with the CLIs installed as user tools from `packages/`.
- For shared indexes only: read-only storage credentials (AWS/R2 read-only keys, `GH_TOKEN`, or mounted NAS path).
- If Mode B encryption is enabled: the `age` binary installed and the team's `age` private identity file saved with `chmod 600 ~/.config/repoloop/age.key`.

## Step-by-Step Procedure

1. **Install the CLIs** from this checkout so they are on PATH for the shell and the editor:
   ```bash
   uv tool install --editable "./packages/repoloop[all]"
   uv tool install --editable ./packages/docindex
   uv tool install --editable ./packages/repomem
   uv tool install --editable ./packages/shellslim
   uv tool update-shell
   ```
   Open a new terminal and run `repoloop version`. Confirm `command -v repoloop` prints a path under `~/.local/bin`, then restart the editor. `uv sync --all-packages --all-extras` is for developing this workspace; it does not put the CLIs on the editor PATH.
2. **Configure workstation defaults** in `~/.config/repoloop/config.toml` (only if not set via env vars):
   ```toml
   [encryption]
   age_identity_file = "~/.config/repoloop/age.key"

   [cache]
   dir = "~/.cache/repoloop"
   max_snapshots = 3
   ```
3. **Prepare the repository:**
   - **Local repo with no index yet:**
     ```bash
     cd /path/to/repo
     repoloop init
     ```
   - **Mode B shared snapshot:**
     ```bash
     cd /path/to/repo
     repoloop pull
     repoloop ensure
     ```
   - **Mode A direct remote:**
     ```bash
     cd /path/to/repo
     repoloop doctor --test-remote
     ```
     Export read-only credentials in your shell profile (or configure `~/.aws/credentials` / `GH_TOKEN`) before this step.
4. **Verify matching query embedder:**
   - Run `repoloop doctor` and confirm `Embedder matches meta`.
   - For low-memory or air-gapped machines where you don't want local embeddings, set `REPOLOOP_EMBEDDING_PROVIDER=none` to use BM25 FTS-only fallback cleanly.
5. **Enable MCP in your IDE.** `repoloop init` writes `.cursor/mcp.json`, `.mcp.json`, and `.vscode/mcp.json` when those files are missing. Invoke `index_status` from your agent.
6. **Optional companions:**
   ```bash
   repoloop init --with-companions
   repoloop init --sessionattach
   repoloop init --localcache
   uv run --package repoloop-core suite-stats --session
   ```
   Re-running `init` with `--sessionattach` or `--localcache` adds only those MCP servers.

## Verification

```bash
repoloop doctor --verify-tables
repoloop status
```

Confirm `status` reports `synced` (or expected `dirty`/`stale` if on a feature branch). For shared storage, also run `repoloop doctor --test-remote`.

## Rollback / Escalation

- If `pull` fails with checksum or decryption errors, see **Runbook 05 (Corrupt Cache or Failed Sync)**.
- If embedder dimensions mismatch `meta`, confirm your `embeddings.model` matches `.repoloop.toml` or see **Runbook 06**.
