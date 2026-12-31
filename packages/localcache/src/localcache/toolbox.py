"""Token-budgeted local cache operations shared by the CLI and MCP server."""

from __future__ import annotations

from pathlib import Path

from localcache.guard import reject_unsafe
from localcache.models import CacheEntry, LocalCacheError
from localcache.paths import telemetry_path
from localcache.store import CacheStore, file_sha256, path_is_stale
from repoloop_core.stats import format_session_stats
from repoloop_core.telemetry import SessionTelemetry
from repoloop_core.tokens import estimate_tokens, truncate_to_tokens

DEFAULT_MAX_TOKENS = 800
HARD_MAX_TOKENS = 2000


class LocalCacheToolbox:
    """Put, fetch, list, and invalidate local prompt-cache handles."""

    def __init__(
        self,
        store: CacheStore | None = None,
        *,
        session_id: str = "default",
        telemetry: SessionTelemetry | None = None,
    ) -> None:
        self.store = store or CacheStore()
        self.telemetry = telemetry or SessionTelemetry(telemetry_path(), session_id)

    def cache_put(
        self,
        text: str,
        source: str,
        path: str | None = None,
        session_id: str | None = None,
        task_id: str | None = None,
        *,
        max_tokens: int | None = None,
    ) -> str:
        budget = _budget(max_tokens)
        try:
            if not text:
                raise LocalCacheError("cache_put requires non-empty text.")
            if not source.strip():
                raise LocalCacheError("cache_put requires a source label.")
            reject_unsafe(text, source)
            resolved = _resolve_path(path)
            digest = file_sha256(Path(resolved)) if resolved else None
            tokens = estimate_tokens(text)
            entry = self.store.put(
                text,
                source=source.strip(),
                path=resolved,
                file_digest=digest,
                session_id=session_id,
                task_id=task_id,
                tokens=tokens,
            )
            rendered = _format_handle(entry)
        except LocalCacheError as exc:
            rendered = str(exc)
            tokens = estimate_tokens(text)
        return self._finish("cache_put", source, rendered, budget, stored_tokens=tokens)

    def cache_get(
        self,
        handle: str,
        from_line: int | None = None,
        *,
        max_tokens: int | None = None,
    ) -> str:
        budget = _budget(max_tokens)
        stored = 0
        try:
            entry = self._require(handle)
            blob = self.store.read_blob(entry.sha256)
            stored = entry.tokens
            start = 1 if from_line is None else from_line
            if start < 1:
                raise LocalCacheError("from_line must be >= 1.")
            lines = blob.splitlines()
            slice_text = "\n".join(lines[start - 1 :])
            header = _format_handle(entry)
            if path_is_stale(entry):
                header += "\n[STALE] path changed; re-fetch from the original tool."
            body = f"{header}\n{slice_text}" if slice_text else header
            self.store.bump("hits")
            self.store.bump("tokens_returned", estimate_tokens(slice_text))
        except LocalCacheError as exc:
            self.store.bump("misses")
            body = str(exc)
        return self._finish("cache_get", handle, body, budget, stored_tokens=stored)

    def cache_peek(self, handle: str, *, max_tokens: int | None = None) -> str:
        budget = _budget(max_tokens)
        try:
            entry = self._require(handle)
            text = _format_handle(entry)
            if path_is_stale(entry):
                text += "\n[STALE] path changed; re-fetch from the original tool."
            self.store.bump("hits")
        except LocalCacheError as exc:
            self.store.bump("misses")
            text = str(exc)
        return self._finish("cache_peek", handle, text, budget, stored_tokens=0)

    def cache_list(
        self,
        session_id: str | None = None,
        task_id: str | None = None,
        *,
        max_tokens: int | None = None,
    ) -> str:
        budget = _budget(max_tokens)
        entries = self.store.list_entries(session_id=session_id, task_id=task_id)
        if not entries:
            text = "No cache entries."
        else:
            lines = [_format_handle(entry) for entry in entries]
            text = "\n\n".join(lines)
        target = session_id or task_id or "all"
        return self._finish("cache_list", target, text, budget, stored_tokens=0)

    def cache_invalidate(self, path: str | None = None, *, max_tokens: int | None = None) -> str:
        budget = _budget(max_tokens)
        resolved = _resolve_path(path) if path else None
        removed = self.store.invalidate(resolved)
        if path and resolved != path:
            removed += self.store.invalidate(path)
        text = f"Invalidated {removed} entr{'y' if removed == 1 else 'ies'}."
        return self._finish("cache_invalidate", path or "stale", text, budget, stored_tokens=0)

    def cache_stats(self, *, max_tokens: int | None = None) -> str:
        budget = _budget(max_tokens)
        return self._finish("cache_stats", "session", self.stats(), budget, stored_tokens=0)

    def stats(self) -> str:
        entries, stored = self.store.counts()
        runtime = self.store.runtime_stats()
        returned = runtime["tokens_returned"]
        totals = self.telemetry.totals()
        lines = [
            format_session_stats(totals, title="localcache session"),
            f"Entries: {entries:,}",
            f"Tokens stored: {stored:,}",
            f"Tokens returned: {returned:,}",
            f"Hits: {runtime['hits']:,} | Misses: {runtime['misses']:,}",
        ]
        if stored:
            lines.append(
                "Returned vs stored: "
                f"{returned:,} / {stored:,} tokens "
                f"({round(100 * returned / stored)}%)"
            )
        return "\n".join(lines)

    def _require(self, handle: str) -> CacheEntry:
        entry = self.store.get_entry(handle)
        if entry is None:
            raise LocalCacheError(f"Unknown handle `{handle}`. Call cache_put or cache_list first.")
        return entry

    def _finish(
        self,
        tool: str,
        target: str,
        text: str,
        budget: int,
        *,
        stored_tokens: int,
    ) -> str:
        truncated = estimate_tokens(text) > budget
        rendered = truncate_to_tokens(text, budget)
        self.telemetry.record(
            tool=tool,
            operation=target,
            input_tokens=stored_tokens or estimate_tokens(target),
            output_tokens=estimate_tokens(rendered),
            truncated=truncated,
        )
        return rendered


def _budget(max_tokens: int | None) -> int:
    if max_tokens is None:
        return DEFAULT_MAX_TOKENS
    if max_tokens < 1:
        return 1
    return min(max_tokens, HARD_MAX_TOKENS)


def _resolve_path(path: str | None) -> str | None:
    if path is None or path == "":
        return None
    return str(Path(path).expanduser().resolve())


def _format_handle(entry: CacheEntry) -> str:
    parts = [
        f"handle={entry.handle}",
        f"tokens={entry.tokens}",
        f"source={entry.source}",
        f"summary={entry.summary}",
    ]
    if entry.path:
        parts.append(f"path={entry.path}")
    if entry.session_id:
        parts.append(f"session_id={entry.session_id}")
    if entry.task_id:
        parts.append(f"task_id={entry.task_id}")
    return "\n".join(parts)
