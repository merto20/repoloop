"""Full and incremental Arrow-batched LanceDB repository index builder."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import lancedb

from repoloop import CHUNKER_VERSION, SCHEMA_VERSION, __version__
from repoloop.config import RepoLoopConfig
from repoloop.discovery import DiscoveredFile, DiscoveryResult, discover_files
from repoloop.embeddings.base import Embedder, create_embedder
from repoloop.git_utils import GitRepoInfo, get_repo_info
from repoloop.parsing.chunker import CodeChunk, chunk_file
from repoloop.parsing.extractor import ExtractedEdge, ExtractedSymbol, extract_file
from repoloop.parsing.registry import detect_language
from repoloop.storage.indexing import AnnStrategy, ensure_table_indexes
from repoloop.storage.maintenance import optimize_database
from repoloop.storage.schemas import (
    ALL_TABLES,
    CHUNKS_TABLE,
    EDGES_TABLE,
    FILES_TABLE,
    META_TABLE,
    SYMBOLS_TABLE,
    MetaRecord,
    build_in_predicate,
    chunks_schema,
    edges_schema,
    files_schema,
    get_latest_meta,
    meta_schema,
    records_to_arrow,
    symbols_schema,
)

logger = logging.getLogger(__name__)

DELETE_BATCH_SIZE = 200


@dataclass(frozen=True)
class BuildReport:
    """Summary of a full or incremental build run."""

    mode: str  # "full" or "incremental"
    db_uri: str
    meta: MetaRecord
    files_total: int
    files_added: int
    files_modified: int
    files_deleted: int
    files_unchanged: int
    symbols_written: int
    edges_written: int
    chunks_written: int
    embeddings_computed: int
    embeddings_reused: int
    ann_strategy: AnnStrategy
    excluded_count: int


def connect_lancedb(
    uri: str | Path,
    *,
    storage_options: dict[str, str] | None = None,
    read_consistency_interval: timedelta | None = None,
) -> Any:
    """Connect to a local or remote (s3://, gs://, az://) LanceDB URI."""
    uri_str = str(uri)
    kwargs: dict[str, Any] = {}
    if storage_options:
        kwargs["storage_options"] = storage_options
    if read_consistency_interval is not None:
        kwargs["read_consistency_interval"] = read_consistency_interval
    return lancedb.connect(uri_str, **kwargs)


def _list_existing_tables(db: Any) -> set[str]:
    if hasattr(db, "list_tables"):
        res = db.list_tables()
        return set(res.tables if hasattr(res, "tables") else res)
    return set(db.table_names())


def _needs_full_rebuild(
    latest_meta: MetaRecord | None,
    *,
    existing_tables: set[str],
    embedder: Embedder,
    force_full: bool,
) -> bool:
    if force_full or latest_meta is None:
        return True
    if not set(ALL_TABLES).issubset(existing_tables):
        return True
    if latest_meta.schema_version != SCHEMA_VERSION:
        logger.info(
            "Schema version changed (%s -> %s); triggering full rebuild",
            latest_meta.schema_version,
            SCHEMA_VERSION,
        )
        return True
    if latest_meta.chunker_version != CHUNKER_VERSION:
        logger.info(
            "Chunker version changed (%s -> %s); triggering full rebuild",
            latest_meta.chunker_version,
            CHUNKER_VERSION,
        )
        return True
    if (
        latest_meta.embedding_model != embedder.model_id
        or latest_meta.embedding_dims != embedder.dims
    ):
        logger.info(
            "Embedding model/dims changed (%s/%d -> %s/%d); triggering full rebuild",
            latest_meta.embedding_model,
            latest_meta.embedding_dims,
            embedder.model_id,
            embedder.dims,
        )
        return True
    return False


def _batched_delete(table: Any, column: str, values: list[str]) -> None:
    for start in range(0, len(values), DELETE_BATCH_SIZE):
        batch = values[start : start + DELETE_BATCH_SIZE]
        table.delete(build_in_predicate(column, batch))


def _fetch_reusable_vectors(chunks_tbl: Any, needed_hashes: set[str]) -> dict[str, list[float]]:
    """Fetch existing (content_hash -> vector) pairs before deleting modified/deleted chunks."""
    if not needed_hashes or chunks_tbl.count_rows() == 0:
        return {}
    reusable: dict[str, list[float]] = {}
    hash_list = sorted(needed_hashes)
    for start in range(0, len(hash_list), DELETE_BATCH_SIZE):
        batch = hash_list[start : start + DELETE_BATCH_SIZE]
        predicate = build_in_predicate("content_hash", batch)
        arrow_tbl = (
            chunks_tbl.search().where(predicate).select(["content_hash", "vector"]).to_arrow()
        )
        for row in arrow_tbl.to_pylist():
            ch = row["content_hash"]
            if ch not in reusable and row["vector"] is not None:
                reusable[ch] = [float(x) for x in row["vector"]]
    return reusable


def _parse_files(
    files: list[DiscoveredFile],
    *,
    known_paths: set[str],
    config: RepoLoopConfig,
) -> tuple[list[dict[str, Any]], list[ExtractedSymbol], list[ExtractedEdge], list[CodeChunk]]:
    file_records: list[dict[str, Any]] = []
    all_symbols: list[ExtractedSymbol] = []
    all_edges: list[ExtractedEdge] = []
    all_chunks: list[CodeChunk] = []

    for f in files:
        spec = detect_language(f.rel_path)
        source_text = f.abs_path.read_text(encoding="utf-8", errors="replace")
        extraction = extract_file(
            f.rel_path,
            source_text,
            known_paths=known_paths,
            spec=spec,
        )
        chunks = chunk_file(
            f.rel_path,
            source_text,
            extraction.symbols,
            config=config.chunking,
            spec=spec,
        )
        file_records.append(
            {
                "rel_path": f.rel_path,
                "language": spec.name,
                "sha256": f.sha256,
                "size_bytes": f.size_bytes,
                "line_count": f.line_count,
            }
        )
        all_symbols.extend(extraction.symbols)
        all_edges.extend(extraction.edges)
        all_chunks.extend(chunks)

    return file_records, all_symbols, all_edges, all_chunks


def build_index(
    repo_root: Path,
    config: RepoLoopConfig,
    *,
    db_uri: str | Path | None = None,
    embedder: Embedder | None = None,
    full: bool = False,
    optimize: bool = True,
    cleanup_older_than: timedelta | None = None,
    repo_info: GitRepoInfo | None = None,
    discovery_result: DiscoveryResult | None = None,
) -> BuildReport:
    """Build or incrementally update a LanceDB repository index with atomic meta commit."""
    root = repo_root.resolve()
    info = repo_info or get_repo_info(root, repo_id_override=config.repo_id)
    discovery = discovery_result or discover_files(root, config.discovery)
    active_embedder = embedder or create_embedder(config.embeddings)

    if db_uri is not None:
        target_uri = str(db_uri)
    elif config.mode == "direct" and config.storage.uri:
        target_uri = config.storage.uri
    else:
        local_path = config.effective_local_db_path(root, info.repo_id)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        target_uri = str(local_path)

    storage_opts = (
        config.storage.resolved_storage_options()
        if target_uri.startswith(("s3://", "gs://", "az://"))
        else None
    )
    db = connect_lancedb(target_uri, storage_options=storage_opts)

    existing_tables = _list_existing_tables(db)
    latest_meta = get_latest_meta(db)
    do_full = _needs_full_rebuild(
        latest_meta,
        existing_tables=existing_tables,
        embedder=active_embedder,
        force_full=full,
    )

    known_paths = {f.rel_path for f in discovery.files}
    current_by_path = {f.rel_path: f for f in discovery.files}

    if do_full:
        logger.info(
            "Starting FULL LanceDB build at %s (%d files)", target_uri, len(discovery.files)
        )
        file_records, symbols, edges, chunks = _parse_files(
            discovery.files,
            known_paths=known_paths,
            config=config,
        )

        # Deduplicate embedding calls by content_hash within the full build too
        unique_hash_to_text: dict[str, str] = {}
        for ch in chunks:
            unique_hash_to_text.setdefault(ch.content_hash, ch.text)

        ordered_hashes = list(unique_hash_to_text.keys())
        vectors_list = (
            active_embedder.embed_batch([unique_hash_to_text[h] for h in ordered_hashes])
            if ordered_hashes
            else []
        )
        hash_to_vec = dict(zip(ordered_hashes, vectors_list, strict=True))
        actual_dims = len(vectors_list[0]) if vectors_list else active_embedder.dims

        chunk_records = [ch.to_record(hash_to_vec[ch.content_hash]) for ch in chunks]
        symbol_records = [s.to_record() for s in symbols]
        edge_records = [e.to_record() for e in edges]

        files_tbl = db.create_table(
            FILES_TABLE,
            data=records_to_arrow(file_records, files_schema()),
            schema=files_schema(),
            mode="overwrite",
        )
        symbols_tbl = db.create_table(
            SYMBOLS_TABLE,
            data=records_to_arrow(symbol_records, symbols_schema()),
            schema=symbols_schema(),
            mode="overwrite",
        )
        edges_tbl = db.create_table(
            EDGES_TABLE,
            data=records_to_arrow(edge_records, edges_schema()),
            schema=edges_schema(),
            mode="overwrite",
        )
        chunks_tbl = db.create_table(
            CHUNKS_TABLE,
            data=records_to_arrow(chunk_records, chunks_schema(actual_dims)),
            schema=chunks_schema(actual_dims),
            mode="overwrite",
        )

        files_added = len(discovery.files)
        files_modified = 0
        files_deleted = 0
        files_unchanged = 0
        embeddings_computed = len(ordered_hashes)
        embeddings_reused = len(chunks) - len(ordered_hashes)
        build_mode = "full"
    else:
        logger.info("Starting INCREMENTAL LanceDB build at %s", target_uri)
        files_tbl = db.open_table(FILES_TABLE)
        symbols_tbl = db.open_table(SYMBOLS_TABLE)
        edges_tbl = db.open_table(EDGES_TABLE)
        chunks_tbl = db.open_table(CHUNKS_TABLE)

        existing_files_rows = (
            files_tbl.to_arrow().select(["rel_path", "sha256"]).to_pylist()
            if files_tbl.count_rows() > 0
            else []
        )
        existing_hashes = {row["rel_path"]: row["sha256"] for row in existing_files_rows}

        deleted_paths = sorted(set(existing_hashes) - set(current_by_path))
        added_paths = sorted(set(current_by_path) - set(existing_hashes))
        modified_paths = sorted(
            p
            for p in (set(existing_hashes) & set(current_by_path))
            if existing_hashes[p] != current_by_path[p].sha256
        )
        unchanged_count = len(current_by_path) - len(added_paths) - len(modified_paths)

        changed_files = [current_by_path[p] for p in [*added_paths, *modified_paths]]
        file_records, symbols, edges, chunks = _parse_files(
            changed_files,
            known_paths=known_paths,
            config=config,
        )

        # Fetch reusable vectors BEFORE deleting modified/deleted chunks
        needed_hashes = {ch.content_hash for ch in chunks}
        reusable_vectors = _fetch_reusable_vectors(chunks_tbl, needed_hashes)

        paths_to_remove = sorted(set(deleted_paths) | set(modified_paths))
        if paths_to_remove:
            _batched_delete(files_tbl, "rel_path", paths_to_remove)
            _batched_delete(symbols_tbl, "rel_path", paths_to_remove)
            _batched_delete(edges_tbl, "from_path", paths_to_remove)
            _batched_delete(chunks_tbl, "rel_path", paths_to_remove)

        # Embed only genuinely unseen content_hashes
        unseen_hash_to_text: dict[str, str] = {}
        for ch in chunks:
            if ch.content_hash not in reusable_vectors:
                unseen_hash_to_text.setdefault(ch.content_hash, ch.text)

        unseen_hashes = list(unseen_hash_to_text.keys())
        new_vectors = (
            active_embedder.embed_batch([unseen_hash_to_text[h] for h in unseen_hashes])
            if unseen_hashes
            else []
        )
        hash_to_vec = dict(reusable_vectors)
        hash_to_vec.update(dict(zip(unseen_hashes, new_vectors, strict=True)))

        actual_dims = (
            len(new_vectors[0])
            if new_vectors
            else (latest_meta.embedding_dims if latest_meta else active_embedder.dims)
        )

        if file_records:
            files_tbl.add(records_to_arrow(file_records, files_schema()))
        if symbols:
            symbols_tbl.add(records_to_arrow([s.to_record() for s in symbols], symbols_schema()))
        if edges:
            edges_tbl.add(records_to_arrow([e.to_record() for e in edges], edges_schema()))
        if chunks:
            chunk_records = [ch.to_record(hash_to_vec[ch.content_hash]) for ch in chunks]
            chunks_tbl.add(records_to_arrow(chunk_records, chunks_schema(actual_dims)))

        files_added = len(added_paths)
        files_modified = len(modified_paths)
        files_deleted = len(deleted_paths)
        files_unchanged = unchanged_count
        embeddings_computed = len(unseen_hashes)
        embeddings_reused = len(chunks) - len(unseen_hashes)
        build_mode = "incremental"

    # Build/refresh scalar, FTS, and adaptive ANN indexes
    ann_strategy = ensure_table_indexes(
        db,
        embedding_dims=actual_dims,
        indexing_config=config.indexing,
    )

    # Compact fragments & prune stale versions before writing atomic meta pointer
    if optimize:
        retention = (
            cleanup_older_than
            if cleanup_older_than is not None
            else timedelta(days=config.indexing.cleanup_older_than_days)
        )
        optimize_database(
            db,
            cleanup_older_than=retention,
            tables=(FILES_TABLE, SYMBOLS_TABLE, EDGES_TABLE, CHUNKS_TABLE),
        )

    # Re-open tables to capture final post-index/post-optimize Lance table versions
    files_ver = int(db.open_table(FILES_TABLE).version)
    symbols_ver = int(db.open_table(SYMBOLS_TABLE).version)
    edges_ver = int(db.open_table(EDGES_TABLE).version)
    chunks_ver = int(db.open_table(CHUNKS_TABLE).version)

    now = datetime.now(UTC)
    meta_record = MetaRecord(
        snapshot_id=f"{info.commit_sha[:12]}-{uuid.uuid4().hex[:8]}",
        schema_version=SCHEMA_VERSION,
        repo_id=info.repo_id,
        repo_url=info.repo_url,
        commit_sha=info.commit_sha,
        branch=info.branch,
        built_at_utc=now,
        embedding_provider=active_embedder.provider,
        embedding_model=active_embedder.model_id,
        embedding_dims=actual_dims,
        chunker_version=CHUNKER_VERSION,
        index_tool_version=__version__,
        files_table_version=files_ver,
        symbols_table_version=symbols_ver,
        edges_table_version=edges_ver,
        chunks_table_version=chunks_ver,
    )

    meta_arrow = records_to_arrow([meta_record.model_dump()], meta_schema())
    if META_TABLE in _list_existing_tables(db):
        db.open_table(META_TABLE).add(meta_arrow)
    else:
        db.create_table(META_TABLE, data=meta_arrow, schema=meta_schema())

    return BuildReport(
        mode=build_mode,
        db_uri=target_uri,
        meta=meta_record,
        files_total=len(discovery.files),
        files_added=files_added,
        files_modified=files_modified,
        files_deleted=files_deleted,
        files_unchanged=files_unchanged,
        symbols_written=len(symbols),
        edges_written=len(edges),
        chunks_written=len(chunks),
        embeddings_computed=embeddings_computed,
        embeddings_reused=embeddings_reused,
        ann_strategy=ann_strategy,
        excluded_count=len(discovery.excluded),
    )
