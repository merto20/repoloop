# repoloop

**Give your coding agent a current map of this repository so it can search, read, and change the right symbols without loading whole files.**

`repoloop` indexes a Git repo locally and exposes compact MCP tools to Cursor, Claude Code, VS Code Copilot, Antigravity IDE, and Codex. A coding task starts with:

`get_repo_map` → `get_task_context` → `get_symbol_source` → `get_change_impact`

This workspace also includes `shellslim` for command output, `docindex` for lockfile-pinned library APIs, and `repomem` for project memory. `sessionattach` and `localcache` are optional. See [Companion tools](./docs/companion-tools.md).

On the pinned three-repo coding-task eval, the suite hit 10/10 gold files versus 9/10 for grep, and loaded 16,472 tokens versus 288,739. Details are in [`eval/results/latest.md`](./eval/results/latest.md).

---

## Quickstart

`repoloop init` defaults to a local snapshot index. Shared storage is optional and comes later.

### 1. Install

Requires Python 3.12+ and `uv`. The first FastEmbed run downloads `BAAI/bge-small-en-v1.5`.

Install the CLIs as user tools from this checkout. `repoloop init` writes MCP configs that launch `repoloop`, `docindex`, and `repomem` by command name, so those commands must be on PATH for your shell **and** your editor.

```bash
git clone <repo-url>
cd repoloop
uv tool install --editable "./packages/repoloop[all]"
uv tool install --editable ./packages/docindex
uv tool install --editable ./packages/repomem
uv tool install --editable ./packages/shellslim
uv tool update-shell
```

Open a new terminal, then confirm the editor can see the same commands:

```bash
command -v repoloop
command -v docindex
command -v repomem
command -v shellslim
```

Each command should print a path under `~/.local/bin`. Restart the editor after `uv tool update-shell` so MCP can spawn those binaries.

Package install names are `repoloop`, `repoloop-docs`, `repoloop-mem`, and `repoloop-shell`. The companion commands stay `docindex`, `repomem`, and `shellslim`.

Install the optional MCP servers before passing their `init` flags:

```bash
uv tool install --editable ./packages/sessionattach
uv tool install --editable ./packages/localcache
```

To develop this workspace, also run `uv sync --all-packages --all-extras`. That creates `.venv` for tests and `uv run`. Activating `.venv` makes `repoloop` work in that terminal only. Other repositories and the editor still need the `uv tool install` commands above.

### 2. Initialize the repository

```bash
cd /path/to/your/repo
source .venv/bin/activate
repoloop init
```

`init` writes `.repoloop.toml` in local snapshot mode, MCP configs for `repoloop`, `docindex`, and `repomem`, including Codex `.codex/config.toml`, and `AGENTS.md` / `CLAUDE.md` / `GEMINI.md` snippets if missing. It then builds the index and runs `doctor`. It does not commit. Existing config is left unchanged unless you pass `--force`.

Optional flags:

```bash
repoloop init --with-companions
repoloop init --sessionattach --localcache
```

`--with-companions` seeds `.repomem`, installs Cursor, Copilot, Claude Code, Antigravity, and Codex memory hooks, and syncs `docindex`. Re-running `init` with `--sessionattach` or `--localcache` adds only those MCP servers.

### 3. Enable MCP and ask a code question

Reload the editor so it starts the MCP servers written by `init`. Then ask the agent a question such as: “Where is authentication token verification implemented, and what would a change there affect?”

If a server fails with `Command "repoloop" not found`, the editor cannot see `~/.local/bin`. Run `uv tool update-shell`, restart the editor, and confirm `command -v repoloop`. If spawn still fails, set each MCP `"command"` to the full path printed by `command -v`.

Useful CLI follow-ups:

```bash
repoloop query "authentication token verification"
repoloop ensure
repoloop mcp --repo .
```

This repository is a `uv` workspace and dogfoods the suite. After `uv sync --all-packages --all-extras`, run `uv run --package repoloop --extra fastembed repoloop init` if the local index is missing. The MCP files in this checkout launch the suite with `uv run --package`. See [docs/agent-integration.md](./docs/agent-integration.md) for copy-paste MCP configs, and [runbooks/01-onboarding-new-repo.md](./runbooks/01-onboarding-new-repo.md) for the full onboarding path.

---

## Keep the index current

After a commit or pull, the next agent session should search HEAD without a manual rebuild:

```bash
repoloop ensure
```

- Missing index: full build
- HEAD moved: incremental build
- Dirty tree with matching HEAD: keep the commit index; MCP source tools still read uncommitted files live

`repoloop mcp` runs `ensure` on startup. Use `repoloop build --full` for recovery. See [runbook 03](./runbooks/03-manual-rebuild-and-incremental-update.md) and [runbook 04](./runbooks/04-stale-or-drifted-index-recovery.md).

---

## Core agent loop

1. `get_repo_map` — orient in the repository
2. `get_task_context` — gather the symbols, callers, and tests for the task
3. `get_symbol_source` — read the code you will change
4. `get_change_impact` — check callers and tests before editing

After a failing test or lint run, compress the command with `shellslim`, then pass `file:line` frames to `get_task_context(locations=...)` or `map_locations`.

Use `docindex` for third-party APIs and `repomem.precheck` before editing risky files. Use `sessionattach` and `localcache` only when those MCP servers are configured.

---

## Supported Languages

- **Tier 1 (Full Tree-sitter AST symbols, signatures, docstrings, import/call/inheritance edges & AST chunking):** Python, TypeScript / TSX, JavaScript / JSX, Go, Rust, Java.
- **Tier 2 (Structured fallback chunking):** Markdown (heading hierarchy), YAML, TOML, JSON, Terraform/HCL, SQL, Dockerfile, Makefile, and plain text.

---

## Workspace Layout

This GitHub repository is a `uv` workspace. Shared agent instructions in `AGENTS.md` apply to every package.

| Package           | Path                     | Role                                                                |
| :---------------- | :----------------------- | :------------------------------------------------------------------ |
| `repoloop-core`   | `packages/core`          | Shared token-budget and session-telemetry helpers                   |
| `repoloop`        | `packages/repoloop`      | Repository indexer, sync, and read-only MCP server                  |
| `repoloop-shell`  | `packages/shellslim`     | Compress test, lint, git, and package-manager output (`shellslim`)  |
| `repoloop-docs`   | `packages/docindex`      | Lockfile-pinned dependency docs and API signatures (`docindex`)     |
| `repoloop-mem`    | `packages/repomem`       | Symbol-linked project memory and ticket/spec briefs (`repomem`)     |
| `repoloop-attach` | `packages/sessionattach` | Attach agents to live Chrome, tmux, database, and debugger sessions |
| `repoloop-cache`  | `packages/localcache`    | Disk cache for large tool outputs and short prompt handles          |

---

## Share an index across machines

Local snapshot mode is enough for one workstation. Share an index only after the local agent loop works. Storage internals live in [Architecture](./docs/architecture.md) and [Schema & Storage Modes](./docs/schema-and-storage-modes.md).

| Mode                                     | Storage Backends                                                                                        | Best For                                                                                                      | Offline?                |
| :--------------------------------------- | :------------------------------------------------------------------------------------------------------ | :------------------------------------------------------------------------------------------------------------ | :---------------------- |
| **Mode A: Direct Object Storage (Live)** | AWS S3, Cloudflare R2, GCS, MinIO (`s3://...`, `gs://...`, `az://...`)                                  | Large repos & monorepos with internet access — Lance range-reads only needed fragments without full downloads | Fallback to local cache |
| **Mode B: Portable Snapshot Archive**    | NAS / SMB, Dropbox, Google Drive, GitHub Releases, S3 archives (`.lance.tar.zst[.age]` + `latest.json`) | Air-gapped/offline laptops, SMB/Dropbox shares, sub-10ms local SSD queries                                    | Yes (100% offline)      |

> **Never open a live `.lance` directory directly over SMB, Dropbox, OneDrive, or iCloud.** Cloud-sync clients and network filesystems corrupt fragment manifests. Always use **Mode B** for shared folders so workstations extract snapshots locally under `~/.cache/repoloop/`.

### Mode B: portable snapshot

```bash
repoloop init --mode snapshot --storage-uri "/Volumes/nas/repoloop"
repoloop push

# On another workstation:
REPOLOOP_STORAGE_URI="/Volumes/nas/repoloop" repoloop pull
repoloop doctor
```

### Mode A: direct object storage

```bash
repoloop init --mode direct --storage-uri "s3://my-bucket/repoloop/my-repo/db/"
export AWS_ENDPOINT_URL="https://<account-id>.r2.cloudflarestorage.com" # optional for R2/MinIO

repoloop doctor --test-remote
```

---

## Documentation & Runbooks

### Documentation (`docs/`)

- [Architecture](./docs/architecture.md) — Suite layout, local index, Mode A vs Mode B, version pinning, incremental reuse, and staleness detection.
- [Schema & Storage Modes](./docs/schema-and-storage-modes.md) — PyArrow schemas for all 5 Lance tables, scalar/FTS/ANN index configs, `latest.json` schema, and `.lance.tar.zst` packaging rules.
- [Configuration Reference](./docs/configuration.md) — `.repoloop.toml`, `REPOLOOP_*` env vars, companion cache dirs, CLI precedence, and shared-storage examples.
- [MCP Tools Reference](./docs/mcp-tools-reference.md) — `repoloop` core-loop tools plus companion schemas, token budgets, and sample agent traces.
- [Agent Integration](./docs/agent-integration.md) — `repoloop init` MCP configs for VS Code Copilot, Claude Code, Cursor, Antigravity IDE, and Codex, plus the core-loop agent snippet.
- [Enforcing `repoloop` on Every Turn](./docs/enforcing-repoloop.md) — Hard `PreToolUse` hooks, `shellslim` command routing, strict rules, and suite telemetry auditing.
- [Security & Privacy](./docs/security-and-privacy.md) — Threat model, mandatory denylist, companion caches, `age` encryption, IAM policies, and Lance time-travel retention risks.
- [Contributing](./CONTRIBUTING.md) — setup, checks, and pull request notes.
- [Contributing & Languages](./docs/contributing-and-languages.md) — `uv` workspace workflow, adding Tree-sitter grammars + `.scm` queries + golden tests, and adding adapters.
- [Security](./SECURITY.md) — private vulnerability reporting.
- [Changelog](./CHANGELOG.md) — release notes.
- [Companion tools](./docs/companion-tools.md) — `shellslim`, `docindex`, `repomem`, `sessionattach`, `localcache`, and the unified `suite-stats --session` audit.

### Operational Runbooks (`runbooks/`)

1. [01 — Onboarding a New Repo](./runbooks/01-onboarding-new-repo.md)
2. [02 — Onboarding a New Workstation](./runbooks/02-onboarding-new-workstation.md)
3. [03 — Manual Rebuild & Incremental Update](./runbooks/03-manual-rebuild-and-incremental-update.md)
4. [04 — Stale or Drifted Index Recovery](./runbooks/04-stale-or-drifted-index-recovery.md)
5. [05 — Corrupt Cache or Failed Sync](./runbooks/05-corrupt-cache-or-failed-sync.md)
6. [06 — Embedding Model or Schema Migration](./runbooks/06-embedding-model-or-schema-migration.md)
7. [07 — Secret Leak in Index Incident](./runbooks/07-secret-leak-in-index-incident.md)
8. [08 — Compaction, ANN Tuning & Scaling](./runbooks/08-compaction-ann-tuning-and-scaling.md)
