"""Token-budgeted compact Markdown formatting for MCP tool responses."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Literal

from repoloop.mcp_server.budget import ResponseBudget
from repoloop.mcp_server.snippets import focus_snippet
from repoloop.storage.query import DependencyResult, SearchHit, SearchResult, SymbolHit
from repoloop.storage.repomap import render_map
from repoloop.storage.schemas import MetaRecord
from repoloop.storage.source import SymbolSource
from repoloop.storage.staleness import StalenessReport

MAX_SNIPPET_LINES = 25
MAX_SNIPPET_CHARS = 1_200
MAX_TOTAL_CHARS = 12_000
MAX_SOURCE_CANDIDATES = 20

SearchDetail = Literal["minimal", "signature", "full"]
OutlineDetail = Literal["full", "skeleton"]


def _clip_snippet(
    text: str,
    *,
    max_lines: int = MAX_SNIPPET_LINES,
    max_chars: int = MAX_SNIPPET_CHARS,
) -> tuple[str, int]:
    """Return displayed text and the number of source lines it covers."""
    lines = text.split("\n")
    out = "\n".join(lines[:max_lines])
    covered = min(len(lines), max_lines)
    if len(out) > max_chars:
        # A partially displayed line can still be useful as the next chunk's first
        # line, unless it already filled an entire snippet by itself.
        covered = max(1, out[:max_chars].count("\n"))
        out = out[:max_chars].rstrip()
    if out != text:
        out += "\n... [truncated]"
    return out, covered


def truncate_snippet(
    text: str, *, max_lines: int = MAX_SNIPPET_LINES, max_chars: int = MAX_SNIPPET_CHARS
) -> str:
    """Enforce per-match line and character ceilings."""
    return _clip_snippet(text, max_lines=max_lines, max_chars=max_chars)[0]


def excerpt_snippet(text: str, query: str | None, language: str) -> tuple[str, list[int]]:
    """Return the displayed snippet and the source-line offsets it shows.

    Snippets within the caps are shown whole. Longer snippets are excerpted around
    query matches when possible, otherwise truncated from the start.
    """
    lines = text.split("\n")
    if len(lines) <= MAX_SNIPPET_LINES and len(text) <= MAX_SNIPPET_CHARS:
        return text, list(range(len(lines)))
    if query:
        focused = focus_snippet(
            lines,
            query,
            language,
            max_lines=MAX_SNIPPET_LINES,
            max_chars=MAX_SNIPPET_CHARS,
        )
        if focused is not None:
            return focused
    clipped, covered = _clip_snippet(text)
    return clipped, list(range(covered))


def _staleness_header(staleness: StalenessReport, returned_paths: list[str]) -> str:
    dirty_hits = staleness.flag_dirty(returned_paths)
    if staleness.indexed_commit == staleness.local_head:
        first = f"[index: {staleness.state}]"
    else:
        first = (
            f"[index: {staleness.state} | indexed={staleness.indexed_commit[:10]} "
            f"| head={staleness.local_head[:10]}]"
        )
    lines = [first]
    if staleness.warning:
        lines.append(f"Warning: {staleness.warning}")
    if dirty_hits:
        lines.append(
            "Dirty local files in results (inspect working copy for latest edits): "
            + ", ".join(dirty_hits)
        )
    return "\n".join(lines)


def _compact_header(staleness: StalenessReport) -> str:
    header = f"[index: {staleness.state}]"
    if staleness.dirty_status.is_dirty:
        header += " [DIRTY]"
    if staleness.state != "synced":
        header += "\nWarning: check working copy."
    return header


def _merge_overlap(previous: SearchHit, hit: SearchHit) -> SearchHit | None:
    """Combine overlapping chunks of one symbol only if the union fits intact."""
    if (
        previous.rel_path != hit.rel_path
        or previous.symbol_name != hit.symbol_name
        or previous.kind != hit.kind
        or previous.end_line < hit.start_line
        or hit.end_line < previous.start_line
    ):
        return None
    prev_lines = previous.text.split("\n")
    hit_lines = hit.text.split("\n")
    if (
        len(prev_lines) != previous.end_line - previous.start_line + 1
        or len(hit_lines) != hit.end_line - hit.start_line + 1
    ):
        return None
    start = min(previous.start_line, hit.start_line)
    end = max(previous.end_line, hit.end_line)
    if end - start + 1 > MAX_SNIPPET_LINES:
        return None
    lines = [""] * (end - start + 1)
    lines[hit.start_line - start : hit.end_line - start + 1] = hit_lines
    lines[previous.start_line - start : previous.end_line - start + 1] = prev_lines
    text = "\n".join(lines)
    if len(text) > MAX_SNIPPET_CHARS:
        return None
    return replace(previous, start_line=start, end_line=end, text=text)


def _unique_snippets(
    hits: list[SearchHit],
    query: str | None = None,
    displayed_lines: list[list[tuple[int, str]]] | None = None,
) -> list[SearchHit]:
    """Keep the highest-ranked occurrence of each displayed source line per file."""
    shown: dict[str, set[int]] = {}
    seen_chunks: set[str] = set()
    snippets: list[SearchHit] = []
    for hit in hits:
        if hit.chunk_id in seen_chunks:
            continue
        seen_chunks.add(hit.chunk_id)
        if hit.previously_returned:
            snippets.append(hit)
            if displayed_lines is not None:
                displayed_lines.append([])
            continue
        # The chunker's synthetic embedding header is not part of the source range.
        body = hit.text
        if body.startswith(f"# File: {hit.rel_path} | Symbol: "):
            body = body.partition("\n")[2]
        lines = body.split("\n")
        seen = shown.setdefault(hit.rel_path, set())
        last = hit.start_line + len(lines) - 1
        if snippets:
            previous = snippets[-1]
            merged = _merge_overlap(previous, replace(hit, end_line=last, text=body))
            if merged and all(
                line not in seen or previous.start_line <= line <= previous.end_line
                for line in range(merged.start_line, merged.end_line + 1)
            ):
                snippets[-1] = merged
                seen.update(range(merged.start_line, merged.end_line + 1))
                if displayed_lines is not None:
                    merged_lines = merged.text.split("\n")
                    displayed_lines[-1] = [
                        (merged.start_line + i, ln) for i, ln in enumerate(merged_lines)
                    ]
                continue
        offset = 0
        while offset < len(lines):
            if hit.start_line + offset in seen:
                offset += 1
                continue
            first = offset
            while offset < len(lines) and hit.start_line + offset not in seen:
                offset += 1
            seg = lines[first:offset]
            text = "\n".join(seg)
            if not text.strip():
                continue
            start = hit.start_line + first
            end = start + offset - first - 1
            # Only lines that will actually be displayed count as shown.
            display, offsets = excerpt_snippet(text, query, hit.language)
            seen.update(start + off for off in offsets)
            snippets.append(replace(hit, start_line=start, end_line=end, text=display))
            if displayed_lines is not None:
                displayed_lines.append([(start + off, seg[off]) for off in offsets])
    return snippets


def format_search_results(
    result: SearchResult,
    staleness: StalenessReport,
    *,
    detail: SearchDetail = "full",
    max_total_chars: int = MAX_TOTAL_CHARS,
    budget: ResponseBudget | None = None,
    query: str | None = None,
    displayed_out: list[tuple[str, list[tuple[int, str]]]] | None = None,
) -> str:
    """Format `search_code` hits within strict snippet and total response budgets."""
    snippet_lines: list[list[tuple[int, str]]] | None = (
        [] if detail == "full" and displayed_out is not None else None
    )
    hits = _unique_snippets(result.hits, query, snippet_lines) if detail == "full" else result.hits
    returned_paths = [h.rel_path for h in hits]
    sections = [_staleness_header(staleness, returned_paths)]
    if result.notice:
        sections.append(f"Note: {result.notice}")
    sections.append(f"Mode: {result.search_mode} | Matches: {len(result.hits)}")
    if len(hits) != len(result.hits):
        sections[-1] += f" | Snippets: {len(hits)}"

    separator = "\n\n" if detail == "full" else "\n"
    header = separator.join(sections)
    blocks: list[str] = []
    block_headers: list[str] = []
    if not hits:
        blocks.append("No matching code chunks found.")

    dirty_set = staleness.dirty_status.all_dirty
    total_len = sum(len(s) for s in sections)

    for idx, hit in enumerate(hits, start=1):
        dirty_tag = " [DIRTY]" if hit.rel_path in dirty_set else ""
        location = f"{hit.rel_path}:{hit.start_line}-{hit.end_line}"
        seen_tag = " [previously returned]" if hit.previously_returned else ""
        if detail == "full":
            sym_part = f" `{hit.symbol_name}` ({hit.kind})" if hit.symbol_name else f" ({hit.kind})"
            heading = (
                f"### {idx}. {location}{sym_part} [score={hit.score:.4f}]{dirty_tag}{seen_tag}"
            )
            block = heading
            if not hit.previously_returned:
                block += f"\n```{hit.language}\n{hit.text}\n```"
            block_headers.append(heading)
        else:
            block = f"{idx}. {location} {hit.symbol_name or hit.kind}{dirty_tag}{seen_tag}"
            if detail == "signature" and hit.signature:
                block += f" — {hit.signature}"
                if hit.docstring:
                    block += f" — {hit.docstring.splitlines()[0][:100]}"
        if budget is None and total_len + len(block) > max_total_chars and idx > 1:
            blocks.append(f"... ({len(hits) - idx + 1} more match(es) omitted for token budget)")
            break
        blocks.append(block)
        total_len += len(block)

    if budget:
        output = budget.render(
            header,
            blocks,
            compact=_compact_header(staleness),
            separator=separator,
        )
    else:
        output = separator.join([header, *blocks])

    if detail == "full" and displayed_out is not None and snippet_lines is not None:
        # Record only lines from snippets whose fenced body actually appeared in `output`.
        for hit, heading, pairs in zip(hits, block_headers, snippet_lines, strict=False):
            if not pairs or heading not in output:
                continue
            pos = output.find(heading)
            after = output[pos + len(heading) :]
            if not after.startswith(f"\n```{hit.language}\n"):
                continue
            body_start = len(f"\n```{hit.language}\n")
            body_end = after.find("\n```", body_start)
            if body_end == -1:
                continue
            emitted_lines = set(after[body_start:body_end].split("\n"))
            kept = [(lineno, line) for lineno, line in pairs if line in emitted_lines]
            if kept:
                displayed_out.append((hit.rel_path, kept))

    return output


def _declaration(sym: SymbolHit) -> str:
    """Avoid emitting inline bodies captured by the index's line-based signatures."""
    signature = sym.signature.strip()
    fallback = f"{sym.kind} {sym.name}"
    if sym.language == "python":
        return signature if signature.endswith(":") else fallback
    if "=" in signature or "{" in signature:
        return fallback
    return signature or fallback


def format_skeleton(
    rel_path: str, symbols: list[SymbolHit], staleness: StalenessReport, budget: ResponseBudget
) -> str:
    """Render indexed declarations in source order, with one file-level citation."""
    path = symbols[0].rel_path if symbols else rel_path
    dirty = " [DIRTY]" if path in staleness.dirty_status.all_dirty else ""
    header = f"{_staleness_header(staleness, [])}\n{path}{dirty}"
    lines: list[str] = []
    parents: list[SymbolHit] = []
    for sym in symbols:
        while parents and (
            parents[-1].end_line < sym.end_line or parents[-1].start_line == sym.start_line
        ):
            parents.pop()
        # Go receivers and Rust impls can be outside the type declaration.
        owner = sym.parent_symbol
        prefix = f"[{owner}] " if owner and not any(p.name == owner for p in parents) else ""
        indent = "    " * len(parents)
        lines.append(f"{sym.start_line}-{sym.end_line} {indent}{prefix}{_declaration(sym)}")
        if sym.end_line > sym.start_line:
            parents.append(sym)
    return budget.render(
        header, lines or ["No matching symbols found."], compact=_compact_header(staleness)
    )


def format_source_message(
    message: str,
    candidates: list[SymbolHit],
    staleness: StalenessReport,
    budget: ResponseBudget,
) -> str:
    """Explain why no single source was returned and list candidates compactly."""
    dirty_set = staleness.dirty_status.all_dirty
    blocks = [
        f"- {c.rel_path}:{c.start_line}-{c.end_line} {c.qualified_name} ({c.kind})"
        + (" [DIRTY]" if c.rel_path in dirty_set else "")
        for c in candidates[:MAX_SOURCE_CANDIDATES]
    ]
    if len(candidates) > MAX_SOURCE_CANDIDATES:
        blocks.append(f"... [{len(candidates) - MAX_SOURCE_CANDIDATES} more]")
    header = _staleness_header(staleness, [])
    compact = _compact_header(staleness)
    if not blocks:
        return budget.render(header, [message], compact=compact)
    return budget.render(f"{header}\n{message}", blocks, compact=compact)


def format_symbol_source(
    source: SymbolSource,
    staleness: StalenessReport,
    budget: ResponseBudget,
    *,
    emitted_end_out: list[int] | None = None,
) -> str:
    """Render one symbol's source, cut at a line boundary with a continuation point."""
    sym = source.symbol
    dirty = sym.rel_path in staleness.dirty_status.all_dirty
    tag = " [DIRTY]" if dirty else ""
    notes: list[str] = []
    if source.local_differs and not dirty:
        notes.append("Note: indexed source; the working copy differs.")
    if not source.complete:
        notes.append("Note: partial source rebuilt from indexed chunks.")

    # Each entry is (last source line covered, rendered text); gaps collapse to one entry.
    entries: list[tuple[int, str]] = []
    gap_start: int | None = None
    for lineno, line in enumerate(source.lines, start=source.start_line):
        if line is None:
            gap_start = gap_start or lineno
            gap = f"... [lines {gap_start}-{lineno} unavailable]"
            if gap_start == lineno:
                entries.append((lineno, gap))
            else:
                entries[-1] = (lineno, gap)
            continue
        gap_start = None
        entries.append((lineno, line))

    longest = max((len(m) for _, t in entries for m in re.findall(r"`{3,}", t)), default=2)
    fence = "`" * (longest + 1)
    label = f"`{sym.qualified_name}` ({sym.kind}){tag}"

    def build(count: int) -> str:
        if count == 0:
            return f"{sym.rel_path}:{sym.start_line}-{sym.end_line} {label} [source omitted; increase max_tokens]"
        end = entries[count - 1][0]
        span = ""
        if (source.start_line, end) != (sym.start_line, sym.end_line):
            span = f" [of {sym.start_line}-{sym.end_line}]"
        body = "\n".join(text for _, text in entries[:count])
        parts = [*notes, f"{sym.rel_path}:{source.start_line}-{end} {label}{span}"]
        parts.append(f"{fence}{sym.language}\n{body}\n{fence}")
        if count < len(entries):
            parts.append(f"... [truncated; continue with from_line={end + 1}]")
        return "\n".join(parts)

    warn_paths = [] if source.from_worktree else [sym.rel_path]
    output = budget.render_prefix(
        _staleness_header(staleness, warn_paths),
        len(entries),
        build,
        compact=_compact_header(staleness),
    )
    if emitted_end_out is not None and "[source omitted;" not in output:
        match = re.search(r"continue with from_line=(\d+)", output)
        if match:
            emitted_end_out.append(int(match.group(1)) - 1)
        elif entries:
            emitted_end_out.append(entries[-1][0])
    return output


def format_task_context(
    sections: list[tuple[str, list[str]]],
    source: str | None,
    staleness: StalenessReport,
    budget: ResponseBudget,
    paths: list[str],
) -> str:
    """Render a prioritized task bundle. Later sections are dropped first."""
    blocks: list[str] = []
    for index, (title, lines) in enumerate(sections):
        if lines:
            blocks.append(title)
            blocks.extend(lines)
        if index == 0 and source:
            blocks.append("SOURCE")
            blocks.append(source)
    if not blocks:
        blocks.append("No matching code found for this task.")
    return budget.render(
        _staleness_header(staleness, paths),
        blocks,
        compact=_compact_header(staleness),
    )


def format_symbol_results(
    symbols: list[SymbolHit],
    staleness: StalenessReport,
    *,
    heading: str = "Symbols",
    budget: ResponseBudget | None = None,
    single_file: bool = False,
    from_worktree: bool = False,
) -> str:
    """Format `find_symbol` or `get_file_outline` output compactly."""
    returned_paths = [] if from_worktree else [s.rel_path for s in symbols]
    lines = [_staleness_header(staleness, returned_paths), f"## {heading} ({len(symbols)})"]
    if not symbols:
        lines.append("No matching symbols found.")

    dirty_set = staleness.dirty_status.all_dirty
    for sym in symbols:
        dirty_tag = "" if single_file else (" [DIRTY]" if sym.rel_path in dirty_set else "")
        loc = (
            f"L{sym.start_line}-{sym.end_line}"
            if single_file
            else f"{sym.rel_path}:{sym.start_line}-{sym.end_line}"
        )
        doc = f" — {sym.docstring.splitlines()[0][:100]}" if sym.docstring else ""
        lines.append(
            f"- `{sym.qualified_name}` ({sym.kind}) at `{loc}`{dirty_tag}: `{sym.signature}`{doc}"
        )
    if budget:
        return budget.render("\n".join(lines[:2]), lines[2:], compact=_compact_header(staleness))
    return "\n".join(lines)


def format_dependencies(
    deps: DependencyResult,
    staleness: StalenessReport,
    *,
    budget: ResponseBudget | None = None,
) -> str:
    """Format `get_dependencies` upstream/downstream edges."""
    touched_paths = [
        p for e in [*deps.upstream, *deps.downstream] for p in (e.from_path, e.to_path) if p
    ]
    lines = [
        _staleness_header(staleness, touched_paths),
        f"## Dependencies for `{deps.target}` (direction={deps.direction}, depth={deps.depth})",
    ]

    if deps.direction in {"upstream", "both"}:
        lines.append(f"\n### Upstream ({len(deps.upstream)})")
        if not deps.upstream:
            lines.append("- None")
        else:
            for e in deps.upstream if budget else deps.upstream[:60]:
                target_label = f"`{e.to_path}` ({e.to_target})" if e.to_path else f"`{e.to_target}`"
                src_label = f"`{e.from_path}:{e.line}`"
                if e.from_symbol:
                    src_label += f" ({e.from_symbol})"
                lines.append(f"- [hop {e.hop}] {src_label} --{e.kind}--> {target_label}")

    if deps.direction in {"downstream", "both"}:
        lines.append(f"\n### Downstream ({len(deps.downstream)})")
        if not deps.downstream:
            lines.append("- None")
        else:
            for e in deps.downstream if budget else deps.downstream[:60]:
                src_label = f"`{e.from_path}:{e.line}`"
                if e.from_symbol:
                    src_label += f" ({e.from_symbol})"
                lines.append(f"- [hop {e.hop}] {src_label} --{e.kind}--> `{e.to_target}`")

    if budget:
        return budget.render("\n".join(lines[:2]), lines[2:], compact=_compact_header(staleness))
    return "\n".join(lines)


def format_repo_map(
    files: list[tuple[str, str]],
    staleness: StalenessReport,
    budget: ResponseBudget,
) -> str:
    """Render a compact repository map, collapsing low-signal dirs before full collapse."""
    dirty = staleness.dirty_status.all_dirty
    header = _staleness_header(staleness, [])
    compact = _compact_header(staleness)
    chosen = ["No indexed files."]
    tiers = (
        (False, True, False),
        (False, True, True),
        (False, False, False),
        (True, False, False),
    )
    for collapsed, include_labels, collapse_low_signal in tiers:
        chosen = render_map(
            files,
            dirty_paths=dirty,
            collapsed=collapsed,
            include_labels=include_labels,
            collapse_low_signal=collapse_low_signal,
        )
        if budget.count("\n".join([header, *chosen])) <= budget.limit:
            break
    return budget.render(header, chosen, compact=compact)


def format_index_status(
    meta: MetaRecord,
    staleness: StalenessReport,
    *,
    mode: str,
    db_uri: str,
    sync_note: str | None = None,
    budget: ResponseBudget | None = None,
) -> str:
    """Format `index_status` report."""
    lines = [
        f"## repoloop Status ({staleness.state})",
        f"- **Repo ID:** `{meta.repo_id}`",
        f"- **Mode:** `{mode}` (`{db_uri}`)",
        f"- **Indexed Commit:** `{meta.commit_sha}` (branch `{meta.branch}`)",
        f"- **Local HEAD:** `{staleness.local_head}` (branch `{staleness.local_branch}`)",
        f"- **Built At (UTC):** `{meta.built_at_utc.isoformat()}`",
        f"- **Embedding Model:** `{meta.embedding_provider}:{meta.embedding_model}` ({meta.embedding_dims}d)",
        f"- **Schema / Chunker:** `v{meta.schema_version}` / `v{meta.chunker_version}`",
        f"- **Pinned Table Versions:** `{meta.table_versions()}`",
    ]
    if staleness.warning:
        lines.insert(1 if budget else len(lines), f"- **Staleness Warning:** {staleness.warning}")
    if staleness.dirty_status.all_dirty:
        sample = sorted(staleness.dirty_status.all_dirty)[:15]
        suffix = (
            f" (+{len(staleness.dirty_status.all_dirty) - 15} more)"
            if len(staleness.dirty_status.all_dirty) > 15
            else ""
        )
        lines.append(f"- **Dirty Local Files:** {', '.join(sample)}{suffix}")
    if sync_note:
        lines.append(f"- **Sync:** {sync_note}")
    if budget:
        start = 2 if staleness.warning else 1
        return budget.render(
            "\n".join(lines[:start]), lines[start:], compact=_compact_header(staleness)
        )
    return "\n".join(lines)
