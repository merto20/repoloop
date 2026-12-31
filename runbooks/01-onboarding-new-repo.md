# Runbook 01: Onboarding a New Repository

## Purpose & Trigger

Use this runbook when enabling `repoloop` for a new Git repository. The default path is local snapshot mode and one command: `repoloop init`. Shared storage, CI publish, and optional companions come after that.

## Prerequisites

- `repoloop` installed (`uv tool install "repoloop[all]"`), or this monorepo checked out with `uv sync --all-packages --all-extras`.
- Git repository with at least one commit.

## Default path: local agent setup

```bash
cd /path/to/repo
repoloop init
```

`init` writes `.repoloop.toml` (`mode = "snapshot"`, telemetry on), Cursor / VS Code / root / Antigravity / Codex MCP configs for `repoloop`, `docindex`, and `repomem`, plus `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, and Copilot instructions if missing. It then prints a discovery summary, runs a full build, and verifies the index. It does **not** commit.

Existing `.repoloop.toml` and MCP files are left unchanged unless you pass `--force`.

Review discovery if the repo has generated trees or secrets:

```bash
repoloop build --dry-run-discovery
```

Then enable the MCP servers in the editor and ask the agent a code question. Useful follow-ups:

```bash
repoloop query "authentication token verification"
repoloop ensure
repoloop mcp --repo .
```

## Optional companions

```bash
repoloop init --with-companions
```

This seeds `.repomem/events.jsonl`, installs memory-loop hooks for Cursor (`.cursor/hooks.json`), Copilot (`.github/hooks/repoloop.json`), Claude Code (`.claude/settings.json`), Antigravity IDE (`.agents/hooks.json`), and Codex (`.codex/hooks.json`), and runs `docindex sync` when `docindex` is on `PATH`.

Add `sessionattach` and/or `localcache` during the first `init`, or later without rebuilding:

```bash
repoloop init --sessionattach
repoloop init --localcache
repoloop init --sessionattach --localcache
```

A re-run with either flag updates the MCP configs and leaves `.repoloop.toml` unchanged.

## Optional shared index (teams)

Use this only after the local loop works.

1. **Choose storage mode:**
   - **Mode A** for large repos/monorepos with S3/R2/GCS.
   - **Mode B** for NAS/SMB/Dropbox shares, GitHub Releases, or offline laptops.
2. **Re-init or edit config** with a storage URI:

   ```bash
   repoloop init --mode snapshot --storage-uri "/Volumes/nas/repoloop"
   # or
   repoloop init --mode direct --storage-uri "s3://my-bucket/repoloop/org-myrepo/db/" --force
   ```

3. **Publish:**
   - **Mode A:** `repoloop build --full` writes the remote URI.
   - **Mode B:** `repoloop build --full` then `repoloop push`.
4. **Enable automated CI indexing:** Add `.github/workflows/index.yml` calling `.github/workflows/reusable-index-repo.yml` on push to `main` and `workflow_dispatch`.

## Verification

```bash
repoloop doctor --verify-tables
repoloop status
```

`doctor` may report `dirty` until the files written by `init` are committed. That is expected.
