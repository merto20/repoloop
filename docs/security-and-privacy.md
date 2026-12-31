# Security & Privacy

## Threat Model

Because `repoloop` stores source code chunks, symbol metadata, and embeddings in shared object storage or snapshot archives, the primary risks are:

1. **Accidental secret ingestion** (`.env`, private keys, credentials, tokens committed or untracked).
2. **Unauthorized access to shared storage** (over-privileged laptop credentials or unencrypted cloud/NAS shares).
3. **Time-travel data retention** (deleted rows remaining readable in historical LanceDB table versions).
4. **Archive tampering or path traversal** during Mode B extraction.

Companion tools add local-only caches that can also retain sensitive text:

5. **`shellslim` spilled logs** in `~/.cache/shellslim/logs/` may contain command output, including secrets printed by tests or CLIs.
6. **`docindex` SQLite cache** in `~/.cache/docindex/` stores third-party docs and signatures from the local environment.
7. **`repomem` events** in `.repomem/events.jsonl` are git-tracked. Do not record secrets, tokens, or private credentials in memory events.
8. **`sessionattach` live sessions** can expose authenticated page text, tmux output, query results, and debugger locals. Keep origin/DSN/DAP allowlists tight, never persist cookies or tokens, and do not copy those values into `.repomem/events.jsonl`.
9. **`localcache` blobs** in `~/.cache/localcache/` retain tool output on disk. Do not cache secrets, env dumps, or chat transcripts.

---

## Mandatory Security Denylist

`discovery.py` enforces a non-disableable denylist on top of `.gitignore`:

- Secrets & keys: `.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `*.crt`, `*.der`, `id_rsa*`, `id_ed25519*`, `id_ecdsa*`, `*secret*`, `credentials.json`, `service-account*.json`, `.npmrc`, `.pypirc`, `.netrc`, `.aws/credentials`, `kubeconfig`.
- Noise & generated files: lockfiles (`package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `uv.lock`, `Cargo.lock`, `go.sum`, ...), minified bundles (`*.min.js`, `*.min.css`, `*.bundle.js`, `*.map`), binary files (NUL-byte / non-UTF8 sniff), symlinks, and files exceeding `max_file_bytes` (default 512 KB).

Run `repoloop build --dry-run-discovery` during onboarding to audit every included path before building.

---

## Encryption at Rest & In Transit

### Mode A (Direct Object Storage — S3 / R2 / GCS)

- Enable bucket **SSE-S3** or **SSE-KMS** (or GCS CMEK) and enforce TLS (`aws:SecureTransport = true`).
- Block public bucket access.

### Mode B (Portable Snapshot Archives — NAS / Dropbox / GH Releases)

- Enable **`age` encryption** in `.repoloop.toml`:
  ```toml
  [encryption]
  enabled = true
  age_recipients = ["age1..."]
  age_identity_file = "~/.config/repoloop/age.key"
  ```
- Archives are stored as `.lance.tar.zst.age`. Checksums (`compressed_sha256` and `uncompressed_sha256`) are verified before extraction, and `validate_tar_member()` blocks absolute paths, `..` traversal, symlinks, hardlinks, and special device nodes.

---

## Least-Privilege IAM Policies

Separate **CI writer** credentials from **workstation reader** credentials:

### Workstation Read-Only Policy (AWS S3)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:ListBucket"],
      "Resource": [
        "arn:aws:s3:::my-org-repoloop",
        "arn:aws:s3:::my-org-repoloop/repoloop/my-repo/*"
      ]
    }
  ]
}
```

### CI Indexer Read-Write Policy (AWS S3)

Grant `s3:GetObject`, `s3:PutObject`, `s3:DeleteObject`, and `s3:ListBucket` scoped strictly to `arn:aws:s3:::my-org-repoloop/repoloop/<repo>/*`.

---

## LanceDB Time-Travel Retention Risks

Because LanceDB keeps historical table versions for time-travel (`checkout()` / `restore()`), **simply calling `table.delete(...)` does NOT purge sensitive data**. Deleted rows remain readable in older `.lance` fragments until pruned with:

```bash
repoloop purge path/to/leaked_file.py
# Or full table optimize:
repoloop optimize --cleanup-older-than 0d --delete-unverified
```

If S3 bucket versioning is enabled, you must also purge non-current object versions and delete markers. Follow [Runbook 07 — Secret Leak in Index Incident](../runbooks/07-secret-leak-in-index-incident.md) immediately if sensitive data ever enters an index.
