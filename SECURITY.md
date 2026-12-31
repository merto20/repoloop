# Security

## Reporting

Report vulnerabilities privately through [GitHub Security Advisories](https://github.com/merto20/repoloop/security/advisories/new). Do not open a public issue for an unfixed leak.

## Scope

`repoloop` stores source chunks, symbols, and embeddings. Companion tools keep local caches and git-tracked project memory. Read [docs/security-and-privacy.md](./docs/security-and-privacy.md) for the threat model, denylist, and encryption notes.

If a secret lands in an index or snapshot, follow [runbooks/07-secret-leak-in-index-incident.md](./runbooks/07-secret-leak-in-index-incident.md).
