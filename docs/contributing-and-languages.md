# Contributing & Adding Languages

This workspace contains `repoloop`, `repoloop-core`, `shellslim`, `docindex`, `repomem`, `sessionattach`, and `localcache`. Shared checks run from the repo root.

## Development Setup (`uv`)

```bash
git clone <repo-url>
cd repoloop
uv sync --all-packages --all-extras

# Format, lint, typecheck, and run tests
uv run ruff format packages tests
uv run ruff check packages tests
uv run pyright packages tests
uv run pytest -v
uv run --package repoloop-core suite-stats --session
```

Companion package notes live in `packages/*/README.md` and [docs/companion-tools.md](./companion-tools.md).

---

## Adding a New Tier 1 Tree-sitter Language

1. **Confirm grammar availability** in `tree-sitter-language-pack`:
   ```bash
   uv run python -c "import tree_sitter_language_pack as tslp; print(tslp.get_language('kotlin'))"
   ```
2. **Create a `.scm` query** under `packages/repoloop/src/repoloop/parsing/queries/<language>.scm` using standard capture names:
   - Symbols: `@class.def` / `@class.name`, `@interface.def` / `@interface.name`, `@type.def` / `@type.name`, `@function.def` / `@function.name`, `@method.def` / `@method.name`, `@constant.def` / `@constant.name`.
   - Edges: `@import.target`, `@export.target`, `@call.target`.
3. **Register file extensions** in `EXTENSION_MAP` inside `packages/repoloop/src/repoloop/parsing/registry.py`.
4. **Update optional helpers** in `packages/repoloop/src/repoloop/parsing/extractor.py` if the language has custom enclosing-parent syntax, inheritance clauses, or relative import path resolution (`resolve_import_path`).
5. **Add golden fixtures & tests** in `packages/repoloop/tests/fixtures/sample_repo/` and `packages/repoloop/tests/unit/test_parsing_and_chunking.py`.

---

## Adding an Embedding Provider

1. Implement the `Embedder` protocol in `packages/repoloop/src/repoloop/embeddings/<provider>.py` (`provider`, `model_id`, `dims`, `embed_batch`, `embed_query`).
2. Add the provider literal to `EmbeddingsConfig.provider` in `packages/repoloop/src/repoloop/config.py`.
3. Wire instantiation inside `create_embedder()` in `packages/repoloop/src/repoloop/embeddings/base.py`.
4. Add unit tests verifying batching, dimension reporting, and `EmbedderUnavailableError` fallback behavior.

---

## Adding a Mode B Storage Adapter

1. Implement `SnapshotStore` (`read_manifest`, `write_manifest`, `upload_artifact`, `download_artifact`, `list_artifacts`, `delete_artifact`) under `packages/repoloop/src/repoloop/sync/`.
2. Ensure `write_manifest()` writes `latest.json` atomically **only after** `upload_artifact()` succeeds.
3. Register the adapter in `StorageConfig.adapter` (`config.py`) and `create_snapshot_store()` (`sync/base.py`).
4. Add a round-trip test in `packages/repoloop/tests/integration/test_sync_and_mcp.py`.
