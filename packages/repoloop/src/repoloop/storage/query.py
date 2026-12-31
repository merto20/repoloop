"""Native LanceDB hybrid search (BM25 + ANN + RRF), symbol, outline, and dependency queries."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from typing import Any, Literal

from lancedb.rerankers import RRFReranker

from repoloop.embeddings.base import Embedder, EmbedderError
from repoloop.storage.schemas import (
    CHUNKS_TABLE,
    EDGES_TABLE,
    FILES_TABLE,
    SYMBOLS_TABLE,
    MetaRecord,
    escape_like_prefix,
    escape_sql_literal,
    get_latest_meta,
    open_pinned_tables,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchHit:
    """Single code search match from the `chunks` table."""

    chunk_id: str
    rel_path: str
    language: str
    symbol_name: str | None
    kind: str
    start_line: int
    end_line: int
    text: str
    score: float
    signature: str | None = None
    docstring: str | None = None
    content_hash: str = ""
    previously_returned: bool = False


@dataclass(frozen=True)
class SearchResult:
    """Complete response from `search_code`."""

    hits: list[SearchHit]
    search_mode: Literal["hybrid", "fts_only", "vector_only"]
    notice: str | None = None


@dataclass(frozen=True)
class SymbolHit:
    """Single symbol match from the `symbols` table."""

    symbol_id: str
    rel_path: str
    language: str
    name: str
    qualified_name: str
    kind: str
    signature: str
    docstring: str | None
    parent_symbol: str | None
    start_line: int
    end_line: int


@dataclass(frozen=True)
class IndexedFile:
    """Identity of a file as recorded when the index was built."""

    rel_path: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class DependencyEdge:
    """Dependency relationship from the `edges` table."""

    from_path: str
    from_symbol: str | None
    to_target: str
    to_path: str | None
    kind: str
    line: int
    hop: int = 1


@dataclass(frozen=True)
class DependencyResult:
    """Upstream and downstream dependency graph around a target file or symbol."""

    target: str
    direction: Literal["upstream", "downstream", "both"]
    depth: int
    upstream: list[DependencyEdge]
    downstream: list[DependencyEdge]


def is_test_path(rel_path: str) -> bool:
    """Return True for common unit-test file locations."""
    path = rel_path.replace("\\", "/").lower()
    name = path.rsplit("/", 1)[-1]
    parts = path.split("/")
    if any(part in {"test", "tests", "__tests__", "spec", "specs"} for part in parts[:-1]):
        return True
    return (
        name.startswith("test_")
        or name.endswith(("_test.py", "_test.go", "_spec.rb", "test.java", "tests.java"))
        or ".test." in name
        or ".spec." in name
    )


def normalize_path_arg(rel_path: str) -> str:
    """Normalize a caller-supplied repo-relative path."""
    norm = rel_path.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def sanitize_fts_query(query: str) -> str:
    """Strip characters that can confuse FTS parsers while preserving code identifiers."""
    cleaned = re.sub(r"[^\w\s./:-]+", " ", query)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def build_filter_expression(
    *,
    path_prefix: str | None = None,
    language: str | None = None,
    kind: str | None = None,
) -> str | None:
    """Construct a safe Lance/DataFusion SQL pre-filter predicate."""
    clauses: list[str] = []
    if path_prefix:
        clauses.append(f"rel_path LIKE {escape_like_prefix(path_prefix)}")
    if language:
        clauses.append(f"language = {escape_sql_literal(language.strip().lower())}")
    if kind:
        clauses.append(f"kind = {escape_sql_literal(kind.strip().lower())}")
    return " AND ".join(clauses) if clauses else None


_SEARCH_COLS = [
    "chunk_id",
    "rel_path",
    "language",
    "symbol_name",
    "kind",
    "start_line",
    "end_line",
    "text",
    "content_hash",
]


class QueryEngine:
    """Read-only query facade operating over version-pinned LanceDB tables."""

    def __init__(
        self,
        db: Any,
        *,
        embedder: Embedder | None = None,
        meta: MetaRecord | None = None,
    ) -> None:
        self._db = db
        self._embedder = embedder
        resolved_meta = meta or get_latest_meta(db)
        if resolved_meta is None:
            raise ValueError("LanceDB index has no meta snapshot; run `repoloop build` first.")
        self._meta = resolved_meta
        self._tables = open_pinned_tables(db, resolved_meta)
        self._has_rows = {name: tbl.count_rows() > 0 for name, tbl in self._tables.items()}

    @property
    def meta(self) -> MetaRecord:
        return self._meta

    def refresh(self) -> MetaRecord:
        """Re-read latest `meta` row and re-pin all 4 data tables."""
        latest = get_latest_meta(self._db)
        if latest is None:
            raise ValueError("meta table has no snapshots")
        self._meta = latest
        self._tables = open_pinned_tables(self._db, latest)
        self._has_rows = {name: tbl.count_rows() > 0 for name, tbl in self._tables.items()}
        return latest

    def search_code(
        self,
        query: str,
        *,
        path_prefix: str | None = None,
        language: str | None = None,
        kind: str | None = None,
        limit: int = 8,
        include_signatures: bool = False,
    ) -> SearchResult:
        """Run native LanceDB hybrid search (BM25 + ANN + RRFReranker) with FTS-only fallback."""
        chunks_tbl = self._tables[CHUNKS_TABLE]
        if not self._has_rows[CHUNKS_TABLE]:
            return SearchResult(hits=[], search_mode="fts_only", notice="Index contains 0 chunks.")

        safe_limit = max(1, min(limit, 50))
        filter_expr = build_filter_expression(
            path_prefix=path_prefix,
            language=language,
            kind=kind,
        )
        sanitized = sanitize_fts_query(query)

        query_vec: list[float] | None = None
        notice: str | None = None
        if self._embedder is not None:
            try:
                query_vec = self._embedder.embed_query(query)
                if len(query_vec) != self._meta.embedding_dims:
                    notice = (
                        f"Embedder dimension mismatch ({len(query_vec)} vs indexed "
                        f"{self._meta.embedding_dims}); falling back to FTS-only search."
                    )
                    query_vec = None
            except (EmbedderError, Exception) as exc:
                logger.warning("Query embedder unavailable (%s); falling back to FTS-only", exc)
                notice = f"Query embedder unavailable ({exc}); using FTS-only search."
                query_vec = None
        else:
            notice = "No query embedder configured; using FTS-only search."

        search_mode: Literal["hybrid", "fts_only", "vector_only"]
        rows: list[dict[str, Any]]

        if query_vec is not None and sanitized:
            search_mode = "hybrid"
            q = (
                chunks_tbl.search(query_type="hybrid")
                .vector(query_vec)
                .text(sanitized)
                .rerank(RRFReranker(K=60))
            )
            if filter_expr:
                q = q.where(filter_expr, prefilter=True)
            rows = q.select(_SEARCH_COLS).limit(safe_limit).to_list()
        elif query_vec is not None:
            search_mode = "vector_only"
            q = chunks_tbl.search(query_vec, query_type="vector")
            if filter_expr:
                q = q.where(filter_expr, prefilter=True)
            rows = q.select(_SEARCH_COLS).limit(safe_limit).to_list()
        else:
            search_mode = "fts_only"
            if not sanitized:
                return SearchResult(hits=[], search_mode="fts_only", notice=notice)
            q = chunks_tbl.search(sanitized, query_type="fts")
            if filter_expr:
                q = q.where(filter_expr, prefilter=True)
            rows = q.select(_SEARCH_COLS).limit(safe_limit).to_list()

        hits: list[SearchHit] = []
        for row in rows:
            raw_score = row.get("_relevance_score")
            if raw_score is None:
                raw_score = row.get("_score")
            if raw_score is None:
                dist = row.get("_distance")
                raw_score = 1.0 / (1.0 + float(dist)) if dist is not None else 0.0
            hits.append(
                SearchHit(
                    chunk_id=row["chunk_id"],
                    rel_path=row["rel_path"],
                    language=row["language"],
                    symbol_name=row.get("symbol_name"),
                    kind=row["kind"],
                    start_line=int(row["start_line"]),
                    end_line=int(row["end_line"]),
                    text=row["text"],
                    score=float(raw_score),
                    content_hash=row.get("content_hash") or "",
                )
            )
        if include_signatures:
            hits = self._with_signatures(hits)
        return SearchResult(hits=hits, search_mode=search_mode, notice=notice)

    def _with_signatures(self, hits: list[SearchHit]) -> list[SearchHit]:
        """Resolve declarations in one pinned-table lookup, including split chunks."""
        keys = {(h.rel_path, h.symbol_name) for h in hits if h.symbol_name}
        if not keys:
            return hits
        predicate = " OR ".join(
            f"(rel_path = {escape_sql_literal(path)} AND qualified_name = {escape_sql_literal(name)})"
            for path, name in sorted(keys)
        )
        rows = (
            self._tables[SYMBOLS_TABLE]
            .search()
            .where(predicate)
            .select(
                ["rel_path", "qualified_name", "start_line", "end_line", "signature", "docstring"]
            )
            .to_arrow()
            .to_pylist()
        )
        enriched = []
        for hit in hits:
            for row in rows:
                if (
                    row["rel_path"] == hit.rel_path
                    and row["qualified_name"] == hit.symbol_name
                    and row["start_line"] <= hit.start_line <= hit.end_line <= row["end_line"]
                ):
                    hit = replace(hit, signature=row["signature"], docstring=row["docstring"])
                    break
            enriched.append(hit)
        return enriched

    def find_symbol(
        self,
        name: str,
        *,
        kind: str | None = None,
        path_prefix: str | None = None,
        limit: int = 20,
    ) -> list[SymbolHit]:
        """Lookup symbols by exact, prefix, or qualified name using scalar indexes."""
        symbols_tbl = self._tables[SYMBOLS_TABLE]
        if not self._has_rows[SYMBOLS_TABLE] or not name.strip():
            return []

        safe_limit = max(1, min(limit, 100))
        needle = name.strip()
        base_clauses: list[str] = []
        extra_filter = build_filter_expression(path_prefix=path_prefix, kind=kind)
        if extra_filter:
            base_clauses.append(extra_filter)

        like_prefix = escape_like_prefix(needle)
        fast_pred = (
            f"(name = {escape_sql_literal(needle)} "
            f"OR qualified_name = {escape_sql_literal(needle)} "
            f"OR name LIKE {like_prefix})"
        )
        rows = (
            symbols_tbl.search()
            .where(" AND ".join([*base_clauses, fast_pred]))
            .limit(safe_limit * 3)
            .to_list()
        )
        if len(rows) < safe_limit:
            escaped_inner = (
                needle.replace("'", "''")
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            inner_pred = f"qualified_name LIKE '%{escaped_inner}%'"
            extra_rows = (
                symbols_tbl.search()
                .where(" AND ".join([*base_clauses, inner_pred]))
                .limit(safe_limit * 3)
                .to_list()
            )
            seen_ids = {r["symbol_id"] for r in rows}
            rows.extend(r for r in extra_rows if r["symbol_id"] not in seen_ids)

        def _rank(row: dict[str, Any]) -> tuple[int, str, int]:
            if row["name"] == needle or row["qualified_name"] == needle:
                tier = 0
            elif row["name"].startswith(needle):
                tier = 1
            else:
                tier = 2
            return (tier, row["rel_path"], int(row["start_line"]))

        rows.sort(key=_rank)
        return [
            SymbolHit(
                symbol_id=r["symbol_id"],
                rel_path=r["rel_path"],
                language=r["language"],
                name=r["name"],
                qualified_name=r["qualified_name"],
                kind=r["kind"],
                signature=r["signature"],
                docstring=r.get("docstring"),
                parent_symbol=r.get("parent_symbol"),
                start_line=int(r["start_line"]),
                end_line=int(r["end_line"]),
            )
            for r in rows[:safe_limit]
        ]

    def get_file_outline(self, rel_path: str) -> list[SymbolHit]:
        """Return all symbols declared in `rel_path`, sorted by start_line."""
        symbols_tbl = self._tables[SYMBOLS_TABLE]
        if not self._has_rows[SYMBOLS_TABLE]:
            return []
        norm = normalize_path_arg(rel_path)
        predicate = f"rel_path = {escape_sql_literal(norm)}"
        rows = symbols_tbl.search().where(predicate).to_arrow().to_pylist()
        rows.sort(key=lambda r: (int(r["start_line"]), int(r["end_line"]), r["qualified_name"]))
        return [
            SymbolHit(
                symbol_id=r["symbol_id"],
                rel_path=r["rel_path"],
                language=r["language"],
                name=r["name"],
                qualified_name=r["qualified_name"],
                kind=r["kind"],
                signature=r["signature"],
                docstring=r.get("docstring"),
                parent_symbol=r.get("parent_symbol"),
                start_line=int(r["start_line"]),
                end_line=int(r["end_line"]),
            )
            for r in rows
        ]

    def find_exact_symbols(
        self, name: str, *, rel_path: str | None = None, line: int | None = None
    ) -> list[SymbolHit]:
        """Find symbols whose name or qualified name equals `name`.

        Falls back to named Markdown sections and config blocks stored only as chunks.
        `line` keeps only candidates whose span contains that line.
        """
        needle = name.strip()
        if not needle:
            return []
        lit = escape_sql_literal(needle)
        scope = (
            f" AND rel_path = {escape_sql_literal(normalize_path_arg(rel_path))}"
            if rel_path
            else ""
        )

        rows = (
            self._tables[SYMBOLS_TABLE]
            .search()
            .where(f"(name = {lit} OR qualified_name = {lit}){scope}")
            .to_arrow()
            .to_pylist()
        )
        hits = [
            SymbolHit(
                symbol_id=r["symbol_id"],
                rel_path=r["rel_path"],
                language=r["language"],
                name=r["name"],
                qualified_name=r["qualified_name"],
                kind=r["kind"],
                signature=r["signature"],
                docstring=r.get("docstring"),
                parent_symbol=r.get("parent_symbol"),
                start_line=int(r["start_line"]),
                end_line=int(r["end_line"]),
            )
            for r in rows
        ]
        if not hits:
            hits = self._named_sections(
                f"symbol_name = {lit} AND kind IN ('section', 'block'){scope}"
            )
        if line is not None:
            hits = [h for h in hits if h.start_line <= line <= h.end_line]
        hits.sort(key=lambda h: (h.rel_path, h.start_line, h.end_line))
        return hits

    def _named_sections(self, predicate: str) -> list[SymbolHit]:
        """Join overlapping chunks of a split section back into one candidate."""
        rows = (
            self._tables[CHUNKS_TABLE]
            .search()
            .where(predicate)
            .select(
                [
                    "chunk_id",
                    "rel_path",
                    "language",
                    "symbol_name",
                    "kind",
                    "start_line",
                    "end_line",
                ]
            )
            .to_arrow()
            .to_pylist()
        )
        rows.sort(key=lambda r: (r["rel_path"], r["start_line"], r["end_line"]))
        sections: list[SymbolHit] = []
        for r in rows:
            start, end = int(r["start_line"]), int(r["end_line"])
            prev = sections[-1] if sections else None
            if prev and prev.rel_path == r["rel_path"] and start <= prev.end_line:
                sections[-1] = replace(prev, end_line=max(prev.end_line, end))
                continue
            sections.append(
                SymbolHit(
                    symbol_id=r["chunk_id"],
                    rel_path=r["rel_path"],
                    language=r["language"],
                    name=r["symbol_name"],
                    qualified_name=r["symbol_name"],
                    kind=r["kind"],
                    signature="",
                    docstring=None,
                    parent_symbol=None,
                    start_line=start,
                    end_line=end,
                )
            )
        return sections

    def find_exact_symbols_batch(self, names: list[str]) -> dict[str, list[SymbolHit]]:
        """Resolve a batch of exact symbol names in one `symbols` table query."""
        unique = sorted({n.strip() for n in names if n.strip()})
        if not unique or not self._has_rows[SYMBOLS_TABLE]:
            return {}
        in_list = ", ".join(escape_sql_literal(n) for n in unique)
        rows = (
            self._tables[SYMBOLS_TABLE]
            .search()
            .where(f"name IN ({in_list}) OR qualified_name IN ({in_list})")
            .to_arrow()
            .to_pylist()
        )
        wanted = set(unique)
        grouped: dict[str, list[SymbolHit]] = {n: [] for n in unique}
        seen_per_key: dict[str, set[str]] = {n: set() for n in unique}
        for r in rows:
            hit = SymbolHit(
                symbol_id=r["symbol_id"],
                rel_path=r["rel_path"],
                language=r["language"],
                name=r["name"],
                qualified_name=r["qualified_name"],
                kind=r["kind"],
                signature=r["signature"],
                docstring=r.get("docstring"),
                parent_symbol=r.get("parent_symbol"),
                start_line=int(r["start_line"]),
                end_line=int(r["end_line"]),
            )
            for key in (hit.name, hit.qualified_name):
                if key in wanted and hit.symbol_id not in seen_per_key[key]:
                    seen_per_key[key].add(hit.symbol_id)
                    grouped[key].append(hit)
        for hits in grouped.values():
            hits.sort(key=lambda h: (h.rel_path, h.start_line, h.end_line))
        return grouped

    def find_test_mentions(self, name: str, *, limit: int = 8) -> list[tuple[str, int, int]]:
        """Return test-file chunks whose text mentions `name`, one span per file."""
        needle = name.strip()
        if not needle or not self._has_rows[CHUNKS_TABLE]:
            return []
        chunks_tbl = self._tables[CHUNKS_TABLE]
        sanitized = sanitize_fts_query(needle)
        rows: list[dict[str, Any]] = []
        if sanitized:
            try:
                rows = (
                    chunks_tbl.search(sanitized, query_type="fts")
                    .select(["rel_path", "start_line", "end_line"])
                    .limit(500)
                    .to_arrow()
                    .to_pylist()
                )
            except Exception:
                rows = []
        if not rows:
            escaped = (
                needle.replace("'", "''")
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            rows = (
                chunks_tbl.search()
                .where(f"text LIKE '%{escaped}%'")
                .select(["rel_path", "start_line", "end_line"])
                .limit(500)
                .to_arrow()
                .to_pylist()
            )
        found: list[tuple[str, int, int]] = []
        seen: set[str] = set()
        for row in sorted(rows, key=lambda r: (r["rel_path"], int(r["start_line"]))):
            path = row["rel_path"]
            if path in seen or not is_test_path(path):
                continue
            seen.add(path)
            found.append((path, int(row["start_line"]), int(row["end_line"])))
            if len(found) >= limit:
                break
        return found

    def get_indexed_file(self, rel_path: str) -> IndexedFile | None:
        if not self._has_rows[FILES_TABLE]:
            return None
        norm = normalize_path_arg(rel_path)
        rows = (
            self._tables[FILES_TABLE]
            .search()
            .where(f"rel_path = {escape_sql_literal(norm)}")
            .select(["rel_path", "sha256", "size_bytes"])
            .to_arrow()
            .to_pylist()
        )
        if not rows:
            return None
        return IndexedFile(rows[0]["rel_path"], rows[0]["sha256"], int(rows[0]["size_bytes"]))

    def get_chunk_lines(self, rel_path: str, start_line: int, end_line: int) -> dict[int, str]:
        """Return the source lines in a range that are stored in indexed chunks."""
        rows = (
            self._tables[CHUNKS_TABLE]
            .search()
            .where(
                f"rel_path = {escape_sql_literal(rel_path)} "
                f"AND start_line <= {int(end_line)} AND end_line >= {int(start_line)}"
            )
            .select(["start_line", "end_line", "text"])
            .to_arrow()
            .to_pylist()
        )
        lines: dict[int, str] = {}
        for r in sorted(rows, key=lambda r: (r["start_line"], r["end_line"])):
            first, last = int(r["start_line"]), int(r["end_line"])
            text = r["text"]
            if text.startswith(f"# File: {rel_path} | Symbol: "):
                text = text.partition("\n")[2]
            body = text.split("\n")
            for lineno in range(max(first, start_line), min(last, end_line) + 1):
                offset = lineno - first
                # The chunker strips trailing blank lines from each chunk body.
                lines.setdefault(lineno, body[offset] if offset < len(body) else "")
        return lines

    def get_dependencies(
        self,
        target: str,
        *,
        direction: Literal["upstream", "downstream", "both"] = "both",
        depth: int = 1,
    ) -> DependencyResult:
        """Query upstream and/or downstream edges for a file path or symbol (depth 1-2)."""
        edges_tbl = self._tables[EDGES_TABLE]
        safe_depth = max(1, min(depth, 2))
        norm_target = target.replace("\\", "/")
        while norm_target.startswith("./"):
            norm_target = norm_target[2:]
        norm_target = norm_target.lstrip("/")

        if not self._has_rows[EDGES_TABLE]:
            return DependencyResult(
                target=norm_target,
                direction=direction,
                depth=safe_depth,
                upstream=[],
                downstream=[],
            )

        upstream: list[DependencyEdge] = []
        downstream: list[DependencyEdge] = []

        if direction in {"upstream", "both"}:
            frontier = {norm_target}
            visited = {norm_target}
            seen_keys: set[tuple[str, str | None, str, str, int]] = set()
            for hop in range(1, safe_depth + 1):
                in_list = ", ".join(escape_sql_literal(node) for node in sorted(frontier))
                pred = f"from_path IN ({in_list}) OR from_symbol IN ({in_list})"
                rows = edges_tbl.search().where(pred).to_arrow().to_pylist()
                next_frontier: set[str] = set()
                for r in rows:
                    key = (
                        r["from_path"],
                        r.get("from_symbol"),
                        r["to_target"],
                        r["kind"],
                        int(r["line"]),
                    )
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    edge = DependencyEdge(
                        from_path=r["from_path"],
                        from_symbol=r.get("from_symbol"),
                        to_target=r["to_target"],
                        to_path=r.get("to_path"),
                        kind=r["kind"],
                        line=int(r["line"]),
                        hop=hop,
                    )
                    upstream.append(edge)
                    if edge.to_path and edge.to_path not in visited:
                        visited.add(edge.to_path)
                        next_frontier.add(edge.to_path)
                frontier = next_frontier
                if not frontier:
                    break

        if direction in {"downstream", "both"}:
            frontier = {norm_target}
            visited = {norm_target}
            seen_keys = set()
            for hop in range(1, safe_depth + 1):
                in_list = ", ".join(escape_sql_literal(node) for node in sorted(frontier))
                pred = f"to_path IN ({in_list}) OR to_target IN ({in_list})"
                rows = edges_tbl.search().where(pred).to_arrow().to_pylist()
                next_frontier = set()
                for r in rows:
                    key = (
                        r["from_path"],
                        r.get("from_symbol"),
                        r["to_target"],
                        r["kind"],
                        int(r["line"]),
                    )
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    edge = DependencyEdge(
                        from_path=r["from_path"],
                        from_symbol=r.get("from_symbol"),
                        to_target=r["to_target"],
                        to_path=r.get("to_path"),
                        kind=r["kind"],
                        line=int(r["line"]),
                        hop=hop,
                    )
                    downstream.append(edge)
                    if edge.from_path and edge.from_path not in visited:
                        visited.add(edge.from_path)
                        next_frontier.add(edge.from_path)
                frontier = next_frontier
                if not frontier:
                    break

        return DependencyResult(
            target=norm_target,
            direction=direction,
            depth=safe_depth,
            upstream=upstream,
            downstream=downstream,
        )

    def list_files(self, *, path_prefix: str | None = None) -> list[tuple[str, str, int]]:
        """Return indexed `(rel_path, language, size_bytes)` rows, optionally under a prefix."""
        files_tbl = self._tables[FILES_TABLE]
        if not self._has_rows[FILES_TABLE]:
            return []
        query = files_tbl.search()
        prefix_filter = build_filter_expression(path_prefix=path_prefix)
        if prefix_filter:
            query = query.where(prefix_filter)
        rows = query.select(["rel_path", "language", "size_bytes"]).to_arrow().to_pylist()
        rows.sort(key=lambda row: row["rel_path"])
        return [(row["rel_path"], row["language"], int(row["size_bytes"])) for row in rows]

    def list_top_level_symbols(self, *, path_prefix: str | None = None) -> dict[str, list[str]]:
        """Return top-level symbol names keyed by file path."""
        symbols_tbl = self._tables[SYMBOLS_TABLE]
        if not self._has_rows[SYMBOLS_TABLE]:
            return {}
        clauses = ["parent_symbol IS NULL", "kind NOT IN ('method', 'module')"]
        prefix_filter = build_filter_expression(path_prefix=path_prefix)
        if prefix_filter:
            clauses.append(prefix_filter)
        rows = (
            symbols_tbl.search()
            .where(" AND ".join(clauses))
            .select(["rel_path", "name", "start_line"])
            .to_arrow()
            .to_pylist()
        )
        grouped: dict[str, list[tuple[int, str]]] = {}
        for row in rows:
            grouped.setdefault(row["rel_path"], []).append((int(row["start_line"]), row["name"]))
        return {path: [name for _, name in sorted(items)] for path, items in grouped.items()}

    def list_imports(self, *, path_prefix: str | None = None) -> dict[str, list[str]]:
        """Return resolved import targets keyed by source file path."""
        edges_tbl = self._tables[EDGES_TABLE]
        if not self._has_rows[EDGES_TABLE]:
            return {}
        clauses = ["kind = 'imports'", "to_path IS NOT NULL"]
        if path_prefix:
            clauses.append(f"from_path LIKE {escape_like_prefix(path_prefix)}")
        rows = (
            edges_tbl.search()
            .where(" AND ".join(clauses))
            .select(["from_path", "to_path"])
            .to_arrow()
            .to_pylist()
        )
        grouped: dict[str, list[str]] = {}
        for row in rows:
            target = row.get("to_path")
            source = row["from_path"]
            if not target or target == source:
                continue
            bucket = grouped.setdefault(source, [])
            if target not in bucket:
                bucket.append(target)
        for targets in grouped.values():
            targets.sort()
        return grouped
