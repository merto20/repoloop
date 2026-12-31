"""Core MCP tool handlers backed by LanceDB QueryEngine, dual-mode sync, and git staleness."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from repoloop.config import RepoLoopConfig
from repoloop.embeddings.base import Embedder, EmbedderError, create_embedder
from repoloop.git_utils import get_repo_info
from repoloop.mcp_server.budget import ResponseBudget
from repoloop.mcp_server.formatting import (
    OutlineDetail,
    SearchDetail,
    excerpt_snippet,
    format_dependencies,
    format_index_status,
    format_repo_map,
    format_search_results,
    format_skeleton,
    format_source_message,
    format_symbol_results,
    format_symbol_source,
    format_task_context,
)
from repoloop.mcp_server.locations import (
    MappedFrame,
    enclosing_symbol,
    extract_frames,
    format_mapped_frame,
    relativize_path,
)
from repoloop.mcp_server.seen import SeenStore
from repoloop.mcp_server.telemetry import CallUsage, SessionUsage, summary_path
from repoloop.memory import matching_memory_lines
from repoloop.parsing.extractor import extract_file
from repoloop.parsing.registry import detect_language, get_parser, get_query
from repoloop.storage.builder import connect_lancedb
from repoloop.storage.changes import (
    all_file_hunks,
    allowed_change,
    changed_files,
    read_revision_text,
    read_worktree_text,
    resolve_revision,
    symbol_changes,
)
from repoloop.storage.query import (
    QueryEngine,
    SearchHit,
    SearchResult,
    SymbolHit,
    is_test_path,
    normalize_path_arg,
)
from repoloop.storage.repomap import (
    file_label,
    is_low_signal_path,
    read_preamble,
    render_map,
)
from repoloop.storage.source import SymbolSource, load_symbol_source
from repoloop.storage.staleness import check_staleness
from repoloop.sync.base import connect_direct_remote, pull_snapshot
from repoloop.sync.cache import SnapshotCache

logger = logging.getLogger(__name__)


class RepoLoopToolbox:
    """Stateful helper serving the MCP tools with startup sync and refresh support."""

    def __init__(
        self,
        repo_root: Path,
        config: RepoLoopConfig,
        *,
        db_uri: str | Path | None = None,
        embedder: Embedder | None = None,
        startup_sync: bool = True,
    ) -> None:
        self._repo_root = repo_root.resolve()
        self._config = config
        self._usage = (
            SessionUsage(summary_path(config.cache.dir, self._repo_root))
            if config.mcp.telemetry
            else None
        )
        self._seen = SeenStore(config.mcp.session_ttl_secs)
        self._live_cache: dict[str, tuple[int, int, str, list[SymbolHit] | None]] = {}
        self._repo_info = get_repo_info(self._repo_root, repo_id_override=config.repo_id)
        self._explicit_db_uri = str(db_uri) if db_uri is not None else None
        self._embedder: Embedder | None = embedder
        self._db: Any = None
        self._active_uri: str = ""
        self._engine: QueryEngine | None = None
        self._last_sync_note: str | None = None

        if self._embedder is None:
            try:
                self._embedder = create_embedder(config.embeddings)
            except EmbedderError as exc:
                logger.warning(
                    "Embedder unavailable at startup (%s); FTS-only fallback active", exc
                )
                self._embedder = None

        self._connect(refresh_remote=startup_sync)

    @property
    def active_uri(self) -> str:
        return self._active_uri

    @property
    def engine(self) -> QueryEngine:
        if self._engine is None:
            raise RuntimeError(
                "Index is not loaded; run `repoloop ensure`, `repoloop build`, or `repoloop pull`."
            )
        return self._engine

    def _connect(self, *, refresh_remote: bool) -> None:
        cfg = self._config
        repo_id = self._repo_info.repo_id

        if self._explicit_db_uri:
            self._active_uri = self._explicit_db_uri
            opts = (
                cfg.storage.resolved_storage_options()
                if self._active_uri.startswith(("s3://", "gs://", "az://"))
                else None
            )
            self._db = connect_lancedb(self._active_uri, storage_options=opts)
            self._engine = QueryEngine(self._db, embedder=self._embedder)
            self._last_sync_note = f"Connected to explicit URI {self._active_uri}."
            return

        if cfg.mode == "direct" and cfg.storage.uri:
            try:
                self._db = connect_direct_remote(cfg)
                self._active_uri = cfg.storage.uri
                self._engine = QueryEngine(self._db, embedder=self._embedder)
                self._last_sync_note = "Connected to Mode A direct remote LanceDB."
                return
            except Exception as exc:
                logger.warning(
                    "Mode A remote connect failed (%s); trying local cache fallback", exc
                )
                self._last_sync_note = f"Remote unavailable ({exc}); fell back to local index."

        # Mode B: try remote pull when configured and requested, else local cache / local build dir
        cache = SnapshotCache(cfg.cache.dir, max_snapshots=cfg.cache.max_snapshots)
        local_dir: Path | None = None

        if refresh_remote and cfg.storage.uri and cfg.mode == "snapshot":
            try:
                pull_res = pull_snapshot(repo_id, cfg, cache=cache)
                local_dir = pull_res.local_lance_dir
                self._last_sync_note = pull_res.message
            except Exception as exc:
                logger.warning("Startup remote sync failed (%s); using local cache", exc)
                self._last_sync_note = f"Remote check failed ({exc}); using cached index."

        if local_dir is None:
            local_dir = cache.get_active_snapshot_dir(repo_id)

        if local_dir is None:
            candidate = cfg.effective_local_db_path(self._repo_root, repo_id)
            if candidate.is_dir():
                local_dir = candidate
                self._last_sync_note = (
                    self._last_sync_note or f"Using local staging DB {candidate}."
                )

        if local_dir is None:
            self._db = None
            self._engine = None
            self._active_uri = ""
            self._last_sync_note = "No index found locally or remotely; run `repoloop ensure`, `repoloop build`, or `repoloop pull`."
            return

        self._active_uri = str(local_dir)
        self._db = connect_lancedb(local_dir)
        self._engine = QueryEngine(self._db, embedder=self._embedder)

    def _budget(
        self, max_tokens: int | None, task_id: str | None, tool: str, target: str, *options: object
    ) -> ResponseBudget:
        usage = None
        if self._usage:
            usage = CallUsage(self._usage, tool, task_id, target, (*options, max_tokens))
        return ResponseBudget.resolve(self._config.mcp, max_tokens, usage)

    def search_code(
        self,
        query: str,
        *,
        path_prefix: str | None = None,
        language: str | None = None,
        kind: str | None = None,
        limit: int = 8,
        detail: SearchDetail | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
        exclude_seen: bool = False,
        force_refresh: bool = False,
        reset_context: bool = False,
    ) -> str:
        detail = detail or self._config.mcp.default_detail
        budget = self._budget(
            max_tokens, task_id, "search_code", query, path_prefix, language, kind, limit, detail
        )
        session_error = self._session_gate(session_id, exclude_seen, reset_context)
        if session_error:
            return session_error
        eng = self.engine
        result = eng.search_code(
            query,
            path_prefix=path_prefix,
            language=language,
            kind=kind,
            limit=limit,
            include_signatures=detail == "signature",
        )
        staleness = check_staleness(self._repo_root, eng.meta)
        if exclude_seen and session_id and not force_refresh:
            result = self._hide_seen_hits(session_id, result, detail or "minimal")
        displayed: list[tuple[str, list[tuple[int, str]]]] | None = (
            [] if exclude_seen and session_id and detail == "full" else None
        )
        output = format_search_results(
            result,
            staleness,
            detail=detail,
            budget=budget,
            query=query,
            displayed_out=displayed,
        )
        if displayed and session_id:
            for path, pairs in displayed:
                self._seen.remember_pairs(session_id, path, pairs)
        return output

    def find_symbol(
        self,
        name: str,
        *,
        kind: str | None = None,
        path_prefix: str | None = None,
        limit: int = 20,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        budget = self._budget(max_tokens, task_id, "find_symbol", name, kind, path_prefix, limit)
        eng = self.engine
        hits = eng.find_symbol(name, kind=kind, path_prefix=path_prefix, limit=limit)
        staleness = check_staleness(self._repo_root, eng.meta)
        return format_symbol_results(
            hits, staleness, heading=f"Symbol matches for `{name}`", budget=budget
        )

    def get_symbol_source(
        self,
        name: str,
        *,
        rel_path: str | None = None,
        line: int | None = None,
        from_line: int | None = None,
        context_lines: int = 0,
        max_tokens: int | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
        exclude_seen: bool = False,
        force_refresh: bool = False,
        reset_context: bool = False,
    ) -> str:
        safe_ctx = max(0, min(context_lines, 20))
        budget = self._budget(
            max_tokens, task_id, "get_symbol_source", name, rel_path, line, from_line, safe_ctx
        )
        session_error = self._session_gate(session_id, exclude_seen, reset_context)
        if session_error:
            return session_error
        eng = self.engine
        staleness = check_staleness(self._repo_root, eng.meta)
        matches = eng.find_exact_symbols(name, rel_path=rel_path, line=line)
        dirty_paths = staleness.dirty_status.all_dirty
        matches = self._refresh_dirty_matches(matches, name, dirty_paths, rel_path, line)
        if len(matches) > 1 and from_line is not None:
            # A continuation line also narrows an otherwise ambiguous lookup.
            matches = [m for m in matches if m.start_line <= from_line <= m.end_line] or matches

        if not matches:
            similar = eng.find_symbol(name, path_prefix=rel_path, limit=5)
            hint = " Similar symbols:" if similar else " Try find_symbol or search_code."
            return format_source_message(
                f"No exact match for `{name}`.{hint}", similar, staleness, budget
            )
        if len(matches) > 1:
            return format_source_message(
                f"`{name}` matches {len(matches)} symbols. Retry with a qualified name, rel_path, or line.",
                matches,
                staleness,
                budget,
            )

        sym = matches[0]
        min_line = max(1, sym.start_line - safe_ctx)
        max_line = sym.end_line + safe_ctx
        if from_line is not None and not min_line <= from_line <= max_line:
            return format_source_message(
                f"from_line must be within {min_line}-{max_line}.", [], staleness, budget
            )
        source = self._load_symbol_source_live(
            eng, sym, dirty_paths, start_line=from_line, context_lines=safe_ctx
        )
        if source is None or all(text is None for text in source.lines):
            return format_source_message(
                f"Source for `{sym.qualified_name}` in {sym.rel_path} is unavailable.",
                [],
                staleness,
                budget,
            )
        if (
            exclude_seen
            and session_id
            and not force_refresh
            and source.complete
            and all(
                not flag
                for flag in self._seen.unseen(
                    session_id,
                    sym.rel_path,
                    source.start_line,
                    [line or "" for line in source.lines],
                )
            )
        ):
            return budget.render(
                f"{sym.rel_path}:{sym.start_line}-{sym.end_line} {sym.qualified_name} [previously returned]",
                [],
                compact="[previously returned]",
            )
        emitted_end: list[int] | None = (
            [] if exclude_seen and session_id and source.complete else None
        )
        output = format_symbol_source(source, staleness, budget, emitted_end_out=emitted_end)
        if emitted_end and session_id and source.complete:
            count = max(0, emitted_end[-1] - source.start_line + 1)
            if count > 0:
                self._seen.remember(
                    session_id,
                    sym.rel_path,
                    source.start_line,
                    [line or "" for line in source.lines[:count]],
                )
        return output

    def _load_symbol_source_live(
        self,
        eng: QueryEngine,
        sym: SymbolHit,
        dirty_paths: frozenset[str],
        *,
        start_line: int | None = None,
        context_lines: int = 0,
    ) -> SymbolSource | None:
        """Load symbol source from the working copy when dirty, else from the index."""
        safe_ctx = max(0, min(context_lines, 20))
        if sym.rel_path in dirty_paths:
            live = self._read_live_file(sym.rel_path)
            if live is not None:
                text = live[0]
                lines = text.splitlines()
                start = max(1, sym.start_line - safe_ctx) if start_line is None else start_line
                end = min(len(lines), sym.end_line + safe_ctx)
                return SymbolSource(
                    sym,
                    start,
                    list(lines[start - 1 : end]),
                    from_worktree=True,
                )
        return load_symbol_source(
            eng,
            sym,
            self._repo_info.root,
            self._config.discovery,
            start_line=start_line,
            context_lines=safe_ctx,
        )

    def _session_gate(
        self, session_id: str | None, exclude_seen: bool, reset_context: bool
    ) -> str | None:
        if (exclude_seen or reset_context) and not session_id:
            return "session_id is required when exclude_seen or reset_context is true."
        if reset_context and session_id:
            self._seen.reset(session_id)
        return None

    def _hide_seen_hits(self, session_id: str, result: SearchResult, detail: str) -> SearchResult:
        hits: list[SearchHit] = []
        for hit in result.hits:
            body = hit.text
            if body.startswith(f"# File: {hit.rel_path} | Symbol: "):
                body = body.partition("\n")[2]
            lines = body.split("\n")
            fresh = self._seen.unseen(session_id, hit.rel_path, hit.start_line, lines)
            if not any(fresh):
                hits.append(replace(hit, previously_returned=True, text=""))
                continue
            if detail == "full" and not all(fresh):
                kept = [line if flag else "..." for line, flag in zip(lines, fresh, strict=True)]
                hits.append(replace(hit, text="\n".join(kept)))
                continue
            hits.append(hit)
        return replace(result, hits=hits)

    def get_task_context(
        self,
        task: str = "",
        *,
        path_prefix: str | None = None,
        locations: list[str] | None = None,
        traceback_text: str | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        budget = self._budget(
            max_tokens, task_id, "get_task_context", task, path_prefix, locations, traceback_text
        )
        eng = self.engine
        staleness = check_staleness(self._repo_root, eng.meta)
        mapped = self._map_frames(locations=locations, traceback_text=traceback_text)
        mapped_lines = [format_mapped_frame(item) for item in mapped]
        mapped_hit = self._primary_mapped_hit(mapped)
        query = task.strip()
        result = (
            eng.search_code(query, path_prefix=path_prefix, limit=8, include_signatures=True)
            if query
            else SearchResult(hits=[], search_mode="fts_only")
        )
        if mapped_hit is not None:
            result = replace(result, hits=[mapped_hit, *result.hits])
        if not result.hits:
            sections = [("MAPPED", mapped_lines)] if mapped_lines else []
            memory = matching_memory_lines(
                self._repo_root,
                self._config.memory_file,
                paths=[item.rel_path for item in mapped if item.rel_path],
            )
            if memory:
                sections.append(("MEMORY", memory))
            return format_task_context(sections, None, staleness, budget, [])

        primary = next(
            (hit for hit in result.hits if not is_test_path(hit.rel_path)), result.hits[0]
        )
        symbols = (
            eng.find_exact_symbols(primary.symbol_name, rel_path=primary.rel_path)
            if primary.symbol_name
            else []
        )
        symbol = next(
            (s for s in symbols if s.start_line <= primary.start_line <= s.end_line),
            symbols[0] if symbols else None,
        )
        label = symbol.qualified_name if symbol else (primary.symbol_name or primary.kind)
        start = symbol.start_line if symbol else primary.start_line
        end = symbol.end_line if symbol else primary.end_line
        dirty = " [DIRTY]" if primary.rel_path in staleness.dirty_status.all_dirty else ""
        signature = f" — {symbol.signature}" if symbol and symbol.signature else ""
        primary_line = f"{primary.rel_path}:{start}-{end} {label}{signature}{dirty}"

        seen = {(primary.rel_path, start, end)}
        related: list[str] = []
        for hit in result.hits:
            key = (hit.rel_path, hit.start_line, hit.end_line)
            if key in seen or is_test_path(hit.rel_path):
                continue
            seen.add(key)
            related.append(
                f"{hit.rel_path}:{hit.start_line}-{hit.end_line} {hit.symbol_name or hit.kind}"
            )
            if len(related) >= 4:
                break

        names = [primary.rel_path]
        if symbol:
            names = list(dict.fromkeys((symbol.qualified_name, symbol.name)))
        callers: list[str] = []
        depends: list[str] = []
        for name in names:
            deps = eng.get_dependencies(name, direction="both", depth=1)
            for edge in deps.downstream:
                if edge.kind != "calls" or edge.from_path == primary.rel_path:
                    continue
                who = edge.from_symbol or edge.from_path
                line = f"{edge.from_path}:{edge.line} {who}"
                if line not in callers:
                    callers.append(line)
            for edge in deps.upstream:
                if edge.kind not in {"calls", "imports", "inherits"}:
                    continue
                dest = edge.to_path or edge.to_target
                line = f"{dest} {edge.to_target}" if edge.to_path else edge.to_target
                if line not in depends and dest != primary.rel_path:
                    depends.append(line)
        callers = callers[:5]
        depends = depends[:5]

        tests = [
            f"{path}:{s}-{e}"
            for path, s, e in eng.find_test_mentions(
                symbol.name if symbol else (primary.symbol_name or "")
            )
        ]

        source_text = None
        if symbol is not None:
            loaded = self._load_symbol_source_live(eng, symbol, staleness.dirty_status.all_dirty)
            if loaded is not None and loaded.complete:
                body = "\n".join(line or "" for line in loaded.lines)
                excerpt, _ = excerpt_snippet(body, task, symbol.language)
                source_text = (
                    f"{symbol.rel_path}:{symbol.start_line}-{symbol.end_line}\n"
                    f"```{symbol.language}\n{excerpt}\n```"
                )

        paths = [primary.rel_path, *[hit.rel_path for hit in result.hits]]
        sections = [("PRIMARY", [primary_line])]
        if mapped_lines:
            sections.append(("MAPPED", mapped_lines))
        memory = matching_memory_lines(
            self._repo_root,
            self._config.memory_file,
            paths=[primary.rel_path],
            symbols=[primary.symbol_name] if primary.symbol_name else None,
        )
        if memory:
            sections.append(("MEMORY", memory))
        sections.extend(
            [
                ("RELATED", related),
                ("CALLERS", callers),
                ("DEPENDS", depends),
                ("TESTS", tests),
            ]
        )
        return format_task_context(
            sections,
            source_text,
            staleness,
            budget,
            paths,
        )

    def map_locations(
        self,
        locations: list[str] | None = None,
        *,
        traceback_text: str | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        budget = self._budget(max_tokens, task_id, "map_locations", "", locations, traceback_text)
        mapped = self._map_frames(locations=locations, traceback_text=traceback_text)
        staleness = check_staleness(self._repo_root, self.engine.meta)
        if not mapped:
            return budget.render(
                format_task_context([], None, staleness, budget, []).split("\n", 1)[0],
                ["No locations or traceback frames found."],
                compact="No locations found.",
            )
        lines = [format_mapped_frame(item) for item in mapped]
        paths = [item.rel_path for item in mapped if item.rel_path]
        return format_task_context(
            [("MAPPED", lines)],
            None,
            staleness,
            budget,
            paths,
        )

    def _map_frames(
        self,
        *,
        locations: list[str] | None,
        traceback_text: str | None,
    ) -> list[MappedFrame]:
        mapped: list[MappedFrame] = []
        for frame in extract_frames(locations=locations, traceback_text=traceback_text):
            rel_path = relativize_path(frame.path, self._repo_root)
            if rel_path is None:
                mapped.append(MappedFrame(frame, None, None, "unresolved"))
                continue
            symbols = self._symbols_for_path(rel_path)
            if symbols is None:
                mapped.append(MappedFrame(frame, rel_path, None, "unresolved"))
                continue
            symbol = enclosing_symbol(symbols, frame.line)
            status = "resolved" if symbol is not None else "unresolved"
            mapped.append(MappedFrame(frame, rel_path, symbol, status))
        return mapped

    def _symbols_for_path(self, rel_path: str) -> list[SymbolHit] | None:
        live = self._live_symbols(rel_path)
        if live is not None:
            return live
        if self.engine.get_indexed_file(rel_path) is None:
            return None
        return self.engine.get_file_outline(rel_path)

    def _primary_mapped_hit(self, mapped: list[MappedFrame]) -> SearchHit | None:
        chosen = next(
            (
                item
                for item in mapped
                if item.symbol is not None and not is_test_path(item.symbol.rel_path)
            ),
            next((item for item in mapped if item.symbol is not None), None),
        )
        if chosen is None or chosen.symbol is None:
            return None
        symbol = chosen.symbol
        return SearchHit(
            chunk_id=symbol.symbol_id,
            rel_path=symbol.rel_path,
            language=symbol.language,
            symbol_name=symbol.qualified_name,
            kind=symbol.kind,
            start_line=symbol.start_line,
            end_line=symbol.end_line,
            text="",
            score=1.0,
            signature=symbol.signature,
            docstring=symbol.docstring,
        )

    def get_change_impact(
        self,
        symbol: str,
        *,
        rel_path: str | None = None,
        line: int | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        budget = self._budget(max_tokens, task_id, "get_change_impact", symbol, rel_path, line)
        eng = self.engine
        staleness = check_staleness(self._repo_root, eng.meta)
        matches = eng.find_exact_symbols(symbol, rel_path=rel_path, line=line)
        if not matches:
            similar = eng.find_symbol(symbol, path_prefix=rel_path, limit=5)
            hint = " Similar symbols:" if similar else " Try find_symbol."
            return format_source_message(
                f"No exact match for `{symbol}`.{hint}", similar, staleness, budget
            )
        if len(matches) > 1:
            return format_source_message(
                f"`{symbol}` matches {len(matches)} symbols. Retry with rel_path or line.",
                matches,
                staleness,
                budget,
            )

        target = matches[0]
        dirty = " [DIRTY]" if target.rel_path in staleness.dirty_status.all_dirty else ""
        definition = [
            f"{target.rel_path}:{target.start_line}-{target.end_line} "
            f"{target.qualified_name} ({target.kind}){dirty}"
        ]

        same_name = len(eng.find_exact_symbols(target.name))
        callers: list[str] = []
        seen_callers: set[str] = set()
        for name in dict.fromkeys((target.qualified_name, target.name)):
            for edge in eng.get_dependencies(name, direction="downstream", depth=1).downstream:
                if edge.kind != "calls" or edge.from_path == target.rel_path:
                    continue
                key = f"{edge.from_path}:{edge.line}"
                if key in seen_callers:
                    continue
                seen_callers.add(key)
                who = edge.from_symbol or edge.from_path
                flag = ""
                if name == target.name and same_name > 1 and edge.to_target == target.name:
                    flag = " [ambiguous]"
                elif edge.to_path:
                    flag = " [resolved]"
                callers.append(f"{key} {who}{flag}")

        depends: list[str] = []
        seen_deps: set[str] = set()
        upstream_edges = [
            edge
            for edge in eng.get_dependencies(
                target.qualified_name, direction="upstream", depth=1
            ).upstream
            if edge.kind in {"calls", "imports", "inherits"}
        ]
        unresolved_targets = [edge.to_target for edge in upstream_edges if not edge.to_path]
        resolved_batch = eng.find_exact_symbols_batch(unresolved_targets)
        for edge in upstream_edges:
            if edge.to_path:
                label = f"{edge.to_path} {edge.to_target} [resolved]"
            else:
                resolved = resolved_batch.get(edge.to_target, [])
                if len(resolved) == 1:
                    hit = resolved[0]
                    label = (
                        f"{hit.rel_path}:{hit.start_line}-{hit.end_line} "
                        f"{hit.qualified_name} [resolved]"
                    )
                elif len(resolved) > 1:
                    label = f"{edge.to_target} [ambiguous]"
                else:
                    label = f"{edge.to_target} [unresolved]"
            if label not in seen_deps:
                seen_deps.add(label)
                depends.append(label)

        tests = [
            f"{path}:{start}-{end}" for path, start, end in eng.find_test_mentions(target.name)
        ]
        paths = [target.rel_path, *[c.split(":", 1)[0] for c in callers]]
        memory = matching_memory_lines(
            self._repo_root,
            self._config.memory_file,
            paths=[target.rel_path],
            symbols=[target.qualified_name, target.name],
        )
        sections = [
            ("DEFINITION", definition),
            (f"CALLERS ({len(callers)})", callers or ["None"]),
            (f"DEPENDENCIES ({len(depends)})", depends or ["None"]),
            (f"RELATED TESTS ({len(tests)})", tests or ["None"]),
        ]
        if memory:
            sections.insert(1, ("MEMORY", memory))
        return format_task_context(
            sections,
            None,
            staleness,
            budget,
            paths,
        )

    def get_file_outline(
        self,
        rel_path: str,
        *,
        detail: OutlineDetail = "full",
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        budget = self._budget(max_tokens, task_id, "get_file_outline", rel_path)
        eng = self.engine
        staleness = check_staleness(self._repo_root, eng.meta)
        norm_path = normalize_path_arg(rel_path)
        hits = eng.get_file_outline(norm_path)
        from_worktree = False
        if norm_path in staleness.dirty_status.all_dirty:
            live = self._live_symbols(norm_path)
            if live is not None:
                hits = live
                from_worktree = True
        if detail == "skeleton":
            return format_skeleton(norm_path, hits, staleness, budget)
        return format_symbol_results(
            hits,
            staleness,
            heading=f"Outline for `{norm_path}`",
            budget=budget,
            single_file=True,
            from_worktree=from_worktree,
        )

    def get_dependencies(
        self,
        target: str,
        *,
        direction: Literal["upstream", "downstream", "both"] = "both",
        depth: int = 1,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        budget = self._budget(max_tokens, task_id, "get_dependencies", target, direction, depth)
        eng = self.engine
        deps = eng.get_dependencies(target, direction=direction, depth=depth)
        staleness = check_staleness(self._repo_root, eng.meta)
        return format_dependencies(deps, staleness, budget=budget)

    def get_changed_context(
        self,
        since: str = "HEAD",
        *,
        detail: Literal["symbols", "hunks"] = "symbols",
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        budget = self._budget(max_tokens, task_id, "get_changed_context", since, detail)
        eng = self.engine
        staleness = check_staleness(self._repo_root, eng.meta)
        sha = resolve_revision(self._repo_root, since)
        if sha is None:
            return budget.render("Invalid since revision.", [], compact="Invalid since revision.")

        sections: list[tuple[str, list[str]]] = []
        limit = self._config.discovery.max_file_bytes
        hunks_by_file = all_file_hunks(self._repo_root, sha) if detail == "hunks" else {}
        for status, path in changed_files(self._repo_root, sha, dirty=staleness.dirty_status):
            if not allowed_change(path, self._config.discovery):
                continue
            label = {"A": "ADDED", "D": "DELETED"}.get(status, "MODIFIED")
            if detail == "hunks":
                if status == "A":
                    lines = ["(new file)"]
                else:
                    lines = hunks_by_file.get(path) or ["(no hunks)"]
            else:
                before = (
                    None if status == "A" else read_revision_text(self._repo_root, sha, path, limit)
                )
                after = None if status == "D" else read_worktree_text(self._repo_root, path, limit)
                lines = symbol_changes(path, before, after) or ["(no symbol changes)"]
            sections.append((f"{label} {path}", lines))
        if not sections:
            sections.append(("CHANGED", ["No local changes."]))
        # `get_changed_context` already reads the working copy; skip redundant dirty-file warning.
        return format_task_context(sections, None, staleness, budget, [])

    def get_repo_map(
        self,
        *,
        path_prefix: str | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
    ) -> str:
        budget = self._budget(max_tokens, task_id, "get_repo_map", path_prefix or "")
        eng = self.engine
        staleness = check_staleness(self._repo_root, eng.meta)
        prefix = normalize_path_arg(path_prefix) if path_prefix else None
        files = eng.list_files(path_prefix=prefix)
        dirty_paths = staleness.dirty_status.all_dirty

        # Check whether labels can possibly fit before doing disk I/O for preambles.
        untracked_paths: list[str] = []
        seen = {path for path, _language, _size in files}
        prefix_dir = prefix.rstrip("/") + "/" if prefix else None
        for rel_path in sorted(staleness.dirty_status.untracked):
            if rel_path in seen or not allowed_change(rel_path, self._config.discovery):
                continue
            if prefix and rel_path != prefix and not rel_path.startswith(prefix_dir or ""):
                continue
            untracked_paths.append(rel_path)

        bare_files = sorted(
            [(path, "") for path, _language, _size in files]
            + [(path, "untracked") for path in untracked_paths],
            key=lambda item: item[0],
        )
        full_unlabeled = render_map(bare_files, dirty_paths=dirty_paths, include_labels=False)
        mixed_unlabeled = render_map(
            bare_files,
            dirty_paths=dirty_paths,
            include_labels=False,
            collapse_low_signal=True,
        )
        need_full_labels = budget.count("\n".join(full_unlabeled)) < budget.limit
        need_mixed_labels = (
            not need_full_labels and budget.count("\n".join(mixed_unlabeled)) < budget.limit
        )

        symbols = (
            eng.list_top_level_symbols(path_prefix=prefix)
            if (need_full_labels or need_mixed_labels)
            else {}
        )
        imports = (
            eng.list_imports(path_prefix=prefix) if (need_full_labels or need_mixed_labels) else {}
        )
        mapped: list[tuple[str, str]] = []
        for rel_path, language, size_bytes in files:
            want_label = need_full_labels or (
                need_mixed_labels and not is_low_signal_path(rel_path)
            )
            if not want_label:
                mapped.append((rel_path, ""))
                continue
            preamble = read_preamble(
                self._repo_root,
                rel_path,
                size_bytes,
                self._config.discovery,
                dirty=rel_path in dirty_paths,
            )
            mapped.append(
                (
                    rel_path,
                    file_label(
                        language=language,
                        preamble=preamble,
                        symbols=symbols.get(rel_path, []),
                        imports=imports.get(rel_path, []),
                        rel_path=rel_path,
                    ),
                )
            )
        for rel_path in untracked_paths:
            mapped.append((rel_path, "untracked"))
        mapped.sort(key=lambda item: item[0])
        return format_repo_map(mapped, staleness, budget)

    def _refresh_dirty_matches(
        self,
        matches: list[SymbolHit],
        name: str,
        dirty_paths: frozenset[str],
        rel_path: str | None,
        line: int | None,
    ) -> list[SymbolHit]:
        """Replace indexed hits from dirty files with symbols parsed from the working copy."""
        needle = name.strip()
        scoped = normalize_path_arg(rel_path) if rel_path else None
        refreshed: list[SymbolHit] = []
        seen_files: set[str] = set()

        def live_matches(path: str, *, prefilter: bool = False) -> list[SymbolHit] | None:
            live = self._live_symbols(path, needle=needle if prefilter else None)
            if live is None:
                return None
            found = [sym for sym in live if sym.name == needle or sym.qualified_name == needle]
            if line is not None:
                found = [sym for sym in found if sym.start_line <= line <= sym.end_line]
            return found

        for match in matches:
            if match.rel_path not in dirty_paths:
                refreshed.append(match)
                continue
            if match.rel_path in seen_files:
                continue
            seen_files.add(match.rel_path)
            live = live_matches(match.rel_path)
            if live is None:
                refreshed.extend(item for item in matches if item.rel_path == match.rel_path)
            else:
                refreshed.extend(live)

        scan = [scoped] if scoped else sorted(dirty_paths)
        found_paths = {item.rel_path for item in refreshed}
        for path in scan:
            if not path or path in found_paths or path in seen_files or path not in dirty_paths:
                continue
            live = live_matches(path, prefilter=True)
            if live:
                refreshed.extend(live)
        refreshed.sort(key=lambda item: (item.rel_path, item.start_line, item.end_line))
        return refreshed

    def _read_live_file(self, rel_path: str) -> tuple[str, list[SymbolHit] | None] | None:
        if not allowed_change(rel_path, self._config.discovery):
            return None
        root = self._repo_root
        path = root / rel_path
        try:
            if path.resolve() != path or not path.is_file():
                self._live_cache.pop(rel_path, None)
                return None
            stat = path.stat()
            if stat.st_size > self._config.discovery.max_file_bytes:
                return None
            cached = self._live_cache.get(rel_path)
            if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
                return cached[2], cached[3]
            text = path.read_text(encoding="utf-8", errors="replace")
            self._live_cache[rel_path] = (stat.st_mtime_ns, stat.st_size, text, None)
            return text, None
        except (OSError, RuntimeError):
            return None

    def _live_symbols(self, rel_path: str, *, needle: str | None = None) -> list[SymbolHit] | None:
        live = self._read_live_file(rel_path)
        if live is None:
            return None
        text, cached_syms = live
        if cached_syms is not None:
            return cached_syms
        if needle is not None and needle not in text:
            return []
        spec = detect_language(rel_path)
        if get_parser(spec) is None or get_query(spec) is None:
            return None
        hits = [
            SymbolHit(
                symbol_id=sym.symbol_id,
                rel_path=sym.rel_path,
                language=sym.language,
                name=sym.name,
                qualified_name=sym.qualified_name,
                kind=sym.kind,
                signature=sym.signature,
                docstring=sym.docstring,
                parent_symbol=sym.parent_symbol,
                start_line=sym.start_line,
                end_line=sym.end_line,
            )
            for sym in extract_file(rel_path, text).symbols
        ]
        cached = self._live_cache.get(rel_path)
        if cached is not None:
            self._live_cache[rel_path] = (cached[0], cached[1], cached[2], hits)
        return hits

    def index_status(
        self, *, refresh: bool = False, max_tokens: int | None = None, task_id: str | None = None
    ) -> str:
        budget = self._budget(max_tokens, task_id, "index_status", "", refresh)
        if refresh:
            if (
                self._config.mode == "direct"
                and self._engine is not None
                and not self._explicit_db_uri
            ):
                self._engine.refresh()
                self._last_sync_note = "Refreshed Mode A pinned meta table versions."
            else:
                self._connect(refresh_remote=True)

        if self._engine is None:
            return budget.render(
                "## repoloop Status (uninitialized)",
                [f"- {self._last_sync_note}"],
                compact="[uninitialized]",
            )

        staleness = check_staleness(self._repo_root, self._engine.meta)
        return format_index_status(
            self._engine.meta,
            staleness,
            mode=self._config.mode,
            db_uri=self._active_uri,
            sync_note=self._last_sync_note,
            budget=budget,
        )
