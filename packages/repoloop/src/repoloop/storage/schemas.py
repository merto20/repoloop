"""PyArrow schemas, SQL escaping helpers, and table models for all 5 LanceDB tables."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pyarrow as pa
from pydantic import BaseModel

META_TABLE = "meta"
FILES_TABLE = "files"
SYMBOLS_TABLE = "symbols"
EDGES_TABLE = "edges"
CHUNKS_TABLE = "chunks"

DATA_TABLES: tuple[str, ...] = (FILES_TABLE, SYMBOLS_TABLE, EDGES_TABLE, CHUNKS_TABLE)
ALL_TABLES: tuple[str, ...] = (META_TABLE, *DATA_TABLES)


def meta_schema() -> pa.Schema:
    return pa.schema(
        [
            pa.field("snapshot_id", pa.string(), nullable=False),
            pa.field("schema_version", pa.int32(), nullable=False),
            pa.field("repo_id", pa.string(), nullable=False),
            pa.field("repo_url", pa.string(), nullable=False),
            pa.field("commit_sha", pa.string(), nullable=False),
            pa.field("branch", pa.string(), nullable=False),
            pa.field("built_at_utc", pa.timestamp("us", tz="UTC"), nullable=False),
            pa.field("embedding_provider", pa.string(), nullable=False),
            pa.field("embedding_model", pa.string(), nullable=False),
            pa.field("embedding_dims", pa.int32(), nullable=False),
            pa.field("chunker_version", pa.string(), nullable=False),
            pa.field("index_tool_version", pa.string(), nullable=False),
            pa.field("files_table_version", pa.int64(), nullable=False),
            pa.field("symbols_table_version", pa.int64(), nullable=False),
            pa.field("edges_table_version", pa.int64(), nullable=False),
            pa.field("chunks_table_version", pa.int64(), nullable=False),
        ]
    )


def files_schema() -> pa.Schema:
    return pa.schema(
        [
            pa.field("rel_path", pa.string(), nullable=False),
            pa.field("language", pa.string(), nullable=False),
            pa.field("sha256", pa.string(), nullable=False),
            pa.field("size_bytes", pa.int64(), nullable=False),
            pa.field("line_count", pa.int32(), nullable=False),
        ]
    )


def symbols_schema() -> pa.Schema:
    return pa.schema(
        [
            pa.field("symbol_id", pa.string(), nullable=False),
            pa.field("rel_path", pa.string(), nullable=False),
            pa.field("language", pa.string(), nullable=False),
            pa.field("name", pa.string(), nullable=False),
            pa.field("qualified_name", pa.string(), nullable=False),
            pa.field("kind", pa.string(), nullable=False),
            pa.field("signature", pa.string(), nullable=False),
            pa.field("docstring", pa.string(), nullable=True),
            pa.field("parent_symbol", pa.string(), nullable=True),
            pa.field("start_line", pa.int32(), nullable=False),
            pa.field("end_line", pa.int32(), nullable=False),
        ]
    )


def edges_schema() -> pa.Schema:
    return pa.schema(
        [
            pa.field("edge_id", pa.string(), nullable=False),
            pa.field("from_path", pa.string(), nullable=False),
            pa.field("from_symbol", pa.string(), nullable=True),
            pa.field("to_target", pa.string(), nullable=False),
            pa.field("to_path", pa.string(), nullable=True),
            pa.field("kind", pa.string(), nullable=False),
            pa.field("line", pa.int32(), nullable=False),
        ]
    )


def chunks_schema(embedding_dims: int) -> pa.Schema:
    return pa.schema(
        [
            pa.field("chunk_id", pa.string(), nullable=False),
            pa.field("rel_path", pa.string(), nullable=False),
            pa.field("language", pa.string(), nullable=False),
            pa.field("symbol_name", pa.string(), nullable=True),
            pa.field("kind", pa.string(), nullable=False),
            pa.field("start_line", pa.int32(), nullable=False),
            pa.field("end_line", pa.int32(), nullable=False),
            pa.field("content_hash", pa.string(), nullable=False),
            pa.field("text", pa.string(), nullable=False),
            pa.field("vector", pa.list_(pa.float32(), embedding_dims), nullable=False),
        ]
    )


class MetaRecord(BaseModel):
    """Typed representation of a row in the append-only `meta` commit log."""

    snapshot_id: str
    schema_version: int
    repo_id: str
    repo_url: str
    commit_sha: str
    branch: str
    built_at_utc: datetime
    embedding_provider: str
    embedding_model: str
    embedding_dims: int
    chunker_version: str
    index_tool_version: str
    files_table_version: int
    symbols_table_version: int
    edges_table_version: int
    chunks_table_version: int

    def table_versions(self) -> dict[str, int]:
        return {
            FILES_TABLE: self.files_table_version,
            SYMBOLS_TABLE: self.symbols_table_version,
            EDGES_TABLE: self.edges_table_version,
            CHUNKS_TABLE: self.chunks_table_version,
        }


def escape_sql_literal(value: str) -> str:
    """Escape a string value for single-quoted Lance/DataFusion SQL predicates."""
    return "'" + value.replace("'", "''") + "'"


def escape_like_prefix(prefix: str) -> str:
    """Build a safe SQL LIKE pattern matching paths starting with `prefix`."""
    normalized = prefix.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.lstrip("/")
    escaped = (
        normalized.replace("'", "''").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    return f"'{escaped}%'"


def build_in_predicate(column: str, values: list[str]) -> str:
    """Build `column IN ('a', 'b', ...)` safely."""
    literals = ", ".join(escape_sql_literal(v) for v in values)
    return f"{column} IN ({literals})"


def records_to_arrow(records: list[dict[str, Any]], schema: pa.Schema) -> pa.Table:
    """Convert row dicts into a PyArrow Table strictly conforming to `schema`."""
    if not records:
        return schema.empty_table()
    columns: dict[str, list[Any]] = {field.name: [] for field in schema}
    for row in records:
        for field in schema:
            columns[field.name].append(row.get(field.name))
    return pa.Table.from_pydict(columns, schema=schema)


def get_latest_meta(db: Any) -> MetaRecord | None:
    """Return the latest row in the append-only `meta` table, or None if absent/empty."""
    existing = set(db.list_tables().tables if hasattr(db, "list_tables") else db.table_names())
    if META_TABLE not in existing:
        return None
    tbl = db.open_table(META_TABLE)
    rows = tbl.to_arrow().to_pylist()
    if not rows:
        return None
    rows.sort(key=lambda r: r["built_at_utc"])
    return MetaRecord.model_validate(rows[-1])


def list_meta_history(db: Any) -> list[MetaRecord]:
    """Return all rows in `meta`, ordered oldest to newest."""
    existing = set(db.list_tables().tables if hasattr(db, "list_tables") else db.table_names())
    if META_TABLE not in existing:
        return []
    tbl = db.open_table(META_TABLE)
    rows = tbl.to_arrow().to_pylist()
    rows.sort(key=lambda r: r["built_at_utc"])
    return [MetaRecord.model_validate(r) for r in rows]


def open_pinned_tables(db: Any, meta: MetaRecord) -> dict[str, Any]:
    """Open all 4 data tables checked out to the exact versions pinned in `meta`."""
    opened: dict[str, Any] = {}
    for table_name, version in meta.table_versions().items():
        tbl = db.open_table(table_name)
        tbl.checkout(version)
        opened[table_name] = tbl
    return opened
