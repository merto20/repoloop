"""LanceDB compaction, version pruning, verification, rollback, and secret-history purging."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from repoloop.storage.schemas import (
    ALL_TABLES,
    CHUNKS_TABLE,
    DATA_TABLES,
    EDGES_TABLE,
    FILES_TABLE,
    META_TABLE,
    SYMBOLS_TABLE,
    MetaRecord,
    build_in_predicate,
    get_latest_meta,
    list_meta_history,
    meta_schema,
    records_to_arrow,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TableStat:
    """Per-table operational metrics."""

    name: str
    version: int
    row_count: int
    num_fragments: int
    num_small_fragments: int
    total_bytes: int
    indices: list[str]


@dataclass(frozen=True)
class VerificationReport:
    """Outcome of verifying LanceDB tables and pinned versions."""

    ok: bool
    meta: MetaRecord | None
    table_stats: list[TableStat]
    errors: list[str]


def _list_existing_tables(db: Any) -> set[str]:
    if hasattr(db, "list_tables"):
        res = db.list_tables()
        return set(res.tables if hasattr(res, "tables") else res)
    return set(db.table_names())


def optimize_database(
    db: Any,
    *,
    cleanup_older_than: timedelta = timedelta(days=7),
    delete_unverified: bool = False,
    tables: tuple[str, ...] = ALL_TABLES,
) -> dict[str, Any]:
    """Compact fragments and prune unreferenced old versions across LanceDB tables."""
    existing = _list_existing_tables(db)
    results: dict[str, Any] = {}
    for name in tables:
        if name not in existing:
            continue
        tbl = db.open_table(name)
        logger.info(
            "Optimizing table %s (cleanup_older_than=%s, delete_unverified=%s)",
            name,
            cleanup_older_than,
            delete_unverified,
        )
        stats = tbl.optimize(
            cleanup_older_than=cleanup_older_than,
            delete_unverified=delete_unverified,
        )
        results[name] = stats
    return results


def get_database_stats(db: Any) -> list[TableStat]:
    """Collect per-table row count, fragment stats, byte size, and active index summary."""
    existing = _list_existing_tables(db)
    stats_list: list[TableStat] = []
    for name in ALL_TABLES:
        if name not in existing:
            continue
        tbl = db.open_table(name)
        raw_stats = tbl.stats()
        frag_stats = raw_stats.get("fragment_stats", {})
        indices = [
            f"{idx.name}:{idx.index_type}({','.join(idx.columns)})" for idx in tbl.list_indices()
        ]
        stats_list.append(
            TableStat(
                name=name,
                version=int(tbl.version),
                row_count=int(raw_stats.get("num_rows", tbl.count_rows())),
                num_fragments=int(frag_stats.get("num_fragments", 0)),
                num_small_fragments=int(frag_stats.get("num_small_fragments", 0)),
                total_bytes=int(raw_stats.get("total_bytes", 0)),
                indices=indices,
            )
        )
    return stats_list


def verify_database(db: Any) -> VerificationReport:
    """Verify that all 5 tables exist, are readable, and latest meta pins valid versions."""
    existing = _list_existing_tables(db)
    errors: list[str] = []

    for required in ALL_TABLES:
        if required not in existing:
            errors.append(f"Missing required table: {required}")

    meta = get_latest_meta(db)
    if meta is None:
        errors.append("meta table has no snapshot rows")
        return VerificationReport(ok=False, meta=None, table_stats=[], errors=errors)

    for tbl_name, pinned_ver in meta.table_versions().items():
        if tbl_name not in existing:
            continue
        try:
            tbl = db.open_table(tbl_name)
            tbl.checkout(pinned_ver)
            _ = tbl.count_rows()
        except Exception as exc:
            errors.append(f"Failed to checkout {tbl_name} at pinned version {pinned_ver}: {exc}")

    table_stats = get_database_stats(db) if not errors else []
    return VerificationReport(
        ok=len(errors) == 0,
        meta=meta,
        table_stats=table_stats,
        errors=errors,
    )


def rollback_to_snapshot(
    db: Any,
    *,
    snapshot_id: str | None = None,
    commit_sha: str | None = None,
    restore_tables: bool = True,
) -> MetaRecord:
    """Roll back to a prior verified snapshot by restoring table versions and appending a meta row."""
    history = list_meta_history(db)
    if not history:
        raise ValueError("Cannot rollback: meta table is empty.")

    target: MetaRecord | None = None
    if snapshot_id:
        for rec in reversed(history):
            if rec.snapshot_id == snapshot_id:
                target = rec
                break
    elif commit_sha:
        for rec in reversed(history):
            if rec.commit_sha == commit_sha or rec.commit_sha.startswith(commit_sha):
                target = rec
                break
    else:
        if len(history) < 2:
            raise ValueError("Cannot rollback: fewer than 2 snapshots exist in meta history.")
        target = history[-2]

    if target is None:
        raise ValueError(
            f"Snapshot not found for snapshot_id={snapshot_id!r}, commit_sha={commit_sha!r}"
        )

    new_versions: dict[str, int] = {}
    for tbl_name, pinned_ver in target.table_versions().items():
        tbl = db.open_table(tbl_name)
        if restore_tables:
            tbl.restore(pinned_ver)
            new_versions[tbl_name] = int(tbl.version)
        else:
            tbl.checkout(pinned_ver)
            new_versions[tbl_name] = pinned_ver

    now = datetime.now(UTC)
    new_meta = MetaRecord(
        snapshot_id=f"{target.commit_sha[:12]}-rollback-{uuid.uuid4().hex[:8]}",
        schema_version=target.schema_version,
        repo_id=target.repo_id,
        repo_url=target.repo_url,
        commit_sha=target.commit_sha,
        branch=target.branch,
        built_at_utc=now,
        embedding_provider=target.embedding_provider,
        embedding_model=target.embedding_model,
        embedding_dims=target.embedding_dims,
        chunker_version=target.chunker_version,
        index_tool_version=target.index_tool_version,
        files_table_version=new_versions[FILES_TABLE],
        symbols_table_version=new_versions[SYMBOLS_TABLE],
        edges_table_version=new_versions[EDGES_TABLE],
        chunks_table_version=new_versions[CHUNKS_TABLE],
    )
    meta_tbl = db.open_table(META_TABLE)
    meta_tbl.add(records_to_arrow([new_meta.model_dump()], meta_schema()))
    return new_meta


def purge_paths_from_history(db: Any, rel_paths: list[str]) -> MetaRecord | None:
    """Delete specified paths from all data tables and purge old Lance versions immediately.

    Used during secret-leak remediation so deleted data does not linger in time-travel history.
    """
    if not rel_paths:
        return get_latest_meta(db)

    existing = _list_existing_tables(db)
    for tbl_name in DATA_TABLES:
        if tbl_name not in existing:
            continue
        tbl = db.open_table(tbl_name)
        col = "from_path" if tbl_name == EDGES_TABLE else "rel_path"
        tbl.delete(build_in_predicate(col, rel_paths))
        if tbl_name == EDGES_TABLE:
            tbl.delete(build_in_predicate("to_path", rel_paths))
        tbl.optimize(cleanup_older_than=timedelta(0), delete_unverified=True)

    latest = get_latest_meta(db)
    if latest is None:
        return None

    updated = latest.model_copy(
        update={
            "snapshot_id": f"{latest.commit_sha[:12]}-purge-{uuid.uuid4().hex[:8]}",
            "built_at_utc": datetime.now(UTC),
            "files_table_version": int(db.open_table(FILES_TABLE).version),
            "symbols_table_version": int(db.open_table(SYMBOLS_TABLE).version),
            "edges_table_version": int(db.open_table(EDGES_TABLE).version),
            "chunks_table_version": int(db.open_table(CHUNKS_TABLE).version),
        }
    )
    meta_tbl = db.open_table(META_TABLE)
    meta_tbl.add(records_to_arrow([updated.model_dump()], meta_schema()))
    meta_tbl.optimize(cleanup_older_than=timedelta(0), delete_unverified=True)
    return updated
