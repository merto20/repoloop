"""Token-budgeted docindex operations shared by the CLI and MCP server."""

from __future__ import annotations

from pathlib import Path

from docindex.indexer import resolve_dependency
from docindex.lockfiles import parse_repo_dependencies
from docindex.models import Library, SearchHit
from docindex.paths import telemetry_path
from docindex.store import DocStore
from repoloop_core.stats import format_session_stats
from repoloop_core.telemetry import SessionTelemetry
from repoloop_core.tokens import estimate_tokens, truncate_to_tokens

DEFAULT_MAX_TOKENS = 800
HARD_MAX_TOKENS = 2000


class DocIndexToolbox:
    """Read-only documentation lookups over the local registry."""

    def __init__(
        self,
        store: DocStore | None = None,
        *,
        session_id: str = "default",
        telemetry: SessionTelemetry | None = None,
    ) -> None:
        self.store = store or DocStore()
        self.telemetry = telemetry or SessionTelemetry(telemetry_path(), session_id)

    def resolve_library(
        self,
        name: str,
        *,
        ecosystem: str | None = None,
        repo_path: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        budget = _budget(max_tokens)
        library = self._resolve(name, ecosystem=ecosystem, repo_path=repo_path)
        if library is None:
            hint = "run: docindex sync --repo ."
            text = f"{name} is not indexed. {hint}"
            return self._finish("resolve_library", name, text, budget)
        text = (
            f"{library.library_id}\n"
            f"version: {library.version}\n"
            f"source: {library.source_type}\n"
            f"chunks: {library.chunk_count}"
        )
        return self._finish("resolve_library", name, text, budget)

    def query_docs(
        self,
        library_id: str,
        query: str,
        *,
        kind: str = "all",
        limit: int = 4,
        max_tokens: int | None = None,
    ) -> str:
        budget = _budget(max_tokens)
        resolved = self._resolve(library_id)
        target = resolved.library_id if resolved else library_id
        hits = self.store.query(target, query, kind=kind, limit=limit)
        if not hits:
            text = f"No docs matched `{query}` in {target}."
            return self._finish("query_docs", query, text, budget)
        blocks = [_format_hit(hit) for hit in hits]
        return self._finish("query_docs", query, "\n\n".join(blocks), budget)

    def get_api_signature(
        self,
        library_id: str,
        symbol: str,
        *,
        max_tokens: int | None = None,
    ) -> str:
        budget = min(_budget(max_tokens), 250)
        resolved = self._resolve(library_id)
        target = resolved.library_id if resolved else library_id
        hit = self.store.get_signature(target, symbol)
        if hit is None:
            text = f"No API signature for `{symbol}` in {target}."
            return self._finish("get_api_signature", symbol, text, budget)
        text = f"{hit.symbol}\n{hit.page_path}\n\n{hit.content}"
        return self._finish("get_api_signature", symbol, text, budget)

    def list_libraries(
        self,
        repo_path: str | None = None,
        *,
        max_tokens: int | None = None,
    ) -> str:
        budget = _budget(max_tokens)
        libraries = self.store.list_libraries()
        if repo_path:
            wanted = {dep.library_id for dep in parse_repo_dependencies(Path(repo_path).resolve())}
            libraries = [lib for lib in libraries if lib.library_id in wanted]
        if not libraries:
            text = "No indexed libraries. run: docindex sync --repo ."
        else:
            text = "\n".join(
                f"{lib.library_id}  {lib.source_type}  chunks={lib.chunk_count}"
                for lib in libraries
            )
        stats = format_session_stats(self.telemetry.totals(), title="docindex session")
        return self._finish("list_libraries", repo_path or "", f"{text}\n\n{stats}", budget)

    def _resolve(
        self,
        name: str,
        *,
        ecosystem: str | None = None,
        repo_path: str | None = None,
    ) -> Library | None:
        direct = self.store.get_library(name)
        if direct is not None:
            return direct
        repo = Path(repo_path).resolve() if repo_path else None
        dep = resolve_dependency(repo, name, ecosystem)
        if dep is not None:
            found = self.store.get_library(dep.library_id)
            if found is not None:
                return found
            matches = self.store.find_libraries(dep.name, ecosystem=dep.ecosystem)
            return matches[0] if matches else None
        matches = self.store.find_libraries(name, ecosystem=ecosystem)
        return matches[0] if matches else None

    def _finish(self, tool: str, target: str, text: str, budget: int) -> str:
        truncated = estimate_tokens(text) > budget
        rendered = truncate_to_tokens(text, budget)
        self.telemetry.record(
            tool=tool,
            operation=target,
            input_tokens=estimate_tokens(target),
            output_tokens=estimate_tokens(rendered),
            truncated=truncated,
        )
        return rendered


def _budget(max_tokens: int | None) -> int:
    if max_tokens is None:
        return DEFAULT_MAX_TOKENS
    return max(1, min(max_tokens, HARD_MAX_TOKENS))


def _format_hit(hit: SearchHit) -> str:
    header = hit.heading_path or hit.symbol or hit.page_path
    return f"{hit.library_id}  {hit.page_path}  {header}  [{hit.kind}]\n{hit.content}"
