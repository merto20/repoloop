"""Adaptive LanceDB vector (ANN), native FTS, and scalar index management."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, Literal

from lancedb.index import FTS, Bitmap, BTree, HnswSq, IvfPq

from repoloop.config import IndexingConfig
from repoloop.storage.schemas import CHUNKS_TABLE, EDGES_TABLE, FILES_TABLE, SYMBOLS_TABLE

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AnnStrategy:
    """Selected vector indexing strategy based on chunk count and vector dimensions."""

    kind: Literal["flat", "IVF_HNSW_SQ", "IVF_PQ"]
    num_partitions: int | None = None
    num_sub_vectors: int | None = None


def select_ann_strategy(
    chunk_count: int,
    embedding_dims: int,
    config: IndexingConfig | None = None,
) -> AnnStrategy:
    """Choose flat scan (<5k), IVF_HNSW_SQ (5k-100k), or IVF_PQ (>100k)."""
    cfg = config or IndexingConfig()
    if chunk_count < cfg.ann_flat_threshold:
        return AnnStrategy(kind="flat")

    num_partitions = max(16, int(math.sqrt(chunk_count)))
    if chunk_count <= cfg.ann_pq_threshold:
        return AnnStrategy(kind="IVF_HNSW_SQ", num_partitions=num_partitions)

    # Ensure embedding_dims is divisible by num_sub_vectors
    target_sv = max(1, embedding_dims // 16)
    while target_sv > 1 and embedding_dims % target_sv != 0:
        target_sv -= 1
    return AnnStrategy(
        kind="IVF_PQ",
        num_partitions=num_partitions,
        num_sub_vectors=target_sv,
    )


def _safe_create_index(table: Any, column: str, config: Any) -> None:
    try:
        table.create_index(column, config=config, replace=True)
    except Exception as exc:
        logger.warning(
            "Skipping index %s on %s.%s: %s",
            type(config).__name__,
            table.name,
            column,
            exc,
        )


def ensure_table_indexes(
    db: Any,
    *,
    embedding_dims: int,
    indexing_config: IndexingConfig | None = None,
) -> AnnStrategy:
    """Build or refresh scalar (BTREE/BITMAP), FTS, and adaptive ANN indexes across tables."""
    # files table
    files_tbl = db.open_table(FILES_TABLE)
    if files_tbl.count_rows() > 0:
        _safe_create_index(files_tbl, "rel_path", BTree())
        _safe_create_index(files_tbl, "language", Bitmap())

    # symbols table
    symbols_tbl = db.open_table(SYMBOLS_TABLE)
    if symbols_tbl.count_rows() > 0:
        _safe_create_index(symbols_tbl, "rel_path", BTree())
        _safe_create_index(symbols_tbl, "language", Bitmap())
        _safe_create_index(symbols_tbl, "name", BTree())
        _safe_create_index(symbols_tbl, "qualified_name", BTree())
        _safe_create_index(symbols_tbl, "kind", Bitmap())
        _safe_create_index(symbols_tbl, "name", FTS(with_position=False))

    # edges table
    edges_tbl = db.open_table(EDGES_TABLE)
    if edges_tbl.count_rows() > 0:
        _safe_create_index(edges_tbl, "from_path", BTree())
        _safe_create_index(edges_tbl, "from_symbol", BTree())
        _safe_create_index(edges_tbl, "to_target", BTree())
        _safe_create_index(edges_tbl, "to_path", BTree())
        _safe_create_index(edges_tbl, "kind", Bitmap())

    # chunks table
    chunks_tbl = db.open_table(CHUNKS_TABLE)
    chunk_count = chunks_tbl.count_rows()
    strategy = select_ann_strategy(chunk_count, embedding_dims, indexing_config)

    if chunk_count > 0:
        _safe_create_index(chunks_tbl, "rel_path", BTree())
        _safe_create_index(chunks_tbl, "language", Bitmap())
        _safe_create_index(chunks_tbl, "kind", Bitmap())
        _safe_create_index(chunks_tbl, "content_hash", BTree())
        _safe_create_index(chunks_tbl, "text", FTS(with_position=False))

        if strategy.kind == "IVF_HNSW_SQ":
            logger.info(
                "Building IVF_HNSW_SQ index on chunks (%d rows, partitions=%s)",
                chunk_count,
                strategy.num_partitions,
            )
            _safe_create_index(
                chunks_tbl,
                "vector",
                HnswSq(distance_type="cosine", num_partitions=strategy.num_partitions),
            )
        elif strategy.kind == "IVF_PQ":
            logger.info(
                "Building IVF_PQ index on chunks (%d rows, partitions=%s, sub_vectors=%s)",
                chunk_count,
                strategy.num_partitions,
                strategy.num_sub_vectors,
            )
            _safe_create_index(
                chunks_tbl,
                "vector",
                IvfPq(
                    distance_type="cosine",
                    num_partitions=strategy.num_partitions,
                    num_sub_vectors=strategy.num_sub_vectors,
                ),
            )
        else:
            logger.debug(
                "Using exact flat cosine search on chunks (%d rows < threshold)",
                chunk_count,
            )

    return strategy
