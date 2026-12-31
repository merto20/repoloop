"""Token-budgeted repomem operations shared by the CLI and MCP server."""

from __future__ import annotations

from pathlib import Path

from repoloop_core.stats import format_session_stats
from repoloop_core.telemetry import SessionTelemetry
from repoloop_core.tokens import estimate_tokens, truncate_to_tokens
from repomem.audit import audit_memories
from repomem.index import MemoryIndex
from repomem.mine import mine_transcripts, render_candidates, write_candidates
from repomem.models import KINDS, MemoryEvent
from repomem.paths import telemetry_path
from repomem.reflect import reflect_note
from repomem.specbrief import get_ticket_brief, list_open_specs
from repomem.store import MemoryStore

DEFAULT_MAX_TOKENS = 400
HARD_MAX_TOKENS = 2000


class RepoMemToolbox:
    """Memory and spec-brief operations for one repository."""

    def __init__(
        self,
        repo: Path,
        *,
        session_id: str = "default",
        store: MemoryStore | None = None,
        index: MemoryIndex | None = None,
        telemetry: SessionTelemetry | None = None,
    ) -> None:
        self.repo = repo.resolve()
        self.store = store or MemoryStore(self.repo)
        self.index = index or MemoryIndex(self.repo, self.store)
        self.telemetry = telemetry or SessionTelemetry(telemetry_path(self.repo), session_id)

    def remember(
        self,
        kind: str,
        title: str,
        text: str,
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
        tags: list[str] | None = None,
        supersedes: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        event = self.store.remember(
            kind=kind,
            title=title,
            text=text,
            paths=paths,
            symbols=symbols,
            tags=tags,
            supersedes=supersedes,
        )
        self.index.refresh()
        return self._finish("remember", title, _format_event(event), max_tokens)

    def recall(
        self,
        query: str,
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
        kinds: list[str] | None = None,
        limit: int = 5,
        max_tokens: int | None = None,
    ) -> str:
        hits = self.index.recall(query, paths=paths, symbols=symbols, kinds=kinds, limit=limit)
        text = "\n".join(_format_event(event) for event in hits) or "No matching memories."
        return self._finish("recall", query, text, max_tokens)

    def precheck(
        self,
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        hits = self.index.precheck(paths=paths, symbols=symbols)
        text = "\n".join(_format_event(event) for event in hits) or "No active gotchas."
        return self._finish("precheck", ",".join(paths or symbols or []), text, max_tokens)

    def catalog(self, max_tokens: int | None = None) -> str:
        events = self.store.active()
        grouped: dict[str, list[MemoryEvent]] = {kind: [] for kind in KINDS}
        for event in events:
            grouped.setdefault(event.kind, []).append(event)
        lines: list[str] = []
        for kind in KINDS:
            items = grouped.get(kind) or []
            if not items:
                continue
            lines.append(f"{kind}:")
            for event in items:
                lines.append(f"  {event.id} {event.title}")
        text = "\n".join(lines) or "No active memories."
        return self._finish("catalog", "", text, max_tokens)

    def audit(self, apply: bool = False, max_tokens: int | None = None) -> str:
        report = audit_memories(self.repo, self.store, apply=apply)
        if apply:
            self.index.refresh()
        return self._finish("audit", "apply" if apply else "report", report.render(), max_tokens)

    def reflect(
        self,
        kind: str,
        title: str,
        text: str,
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
        tags: list[str] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        event, message = reflect_note(
            self.store,
            kind=kind,
            title=title,
            text=text,
            paths=paths,
            symbols=symbols,
            tags=tags,
        )
        if event is not None:
            self.index.refresh()
            message = _format_event(event)
        return self._finish("reflect", title, message, max_tokens)

    def mine(
        self,
        transcripts_dir: str | None = None,
        write_ids: list[str] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        root = Path(transcripts_dir).expanduser() if transcripts_dir else None
        candidates = mine_transcripts(self.repo, self.store, transcripts_dir=root)
        text = render_candidates(candidates)
        if write_ids:
            written = write_candidates(self.store, candidates, write_ids)
            self.index.refresh()
            extra = "wrote: " + ", ".join(written) if written else "wrote: none"
            text = f"{text}\n{extra}"
        return self._finish("mine", transcripts_dir or "", text, max_tokens)

    def resolve(
        self,
        id: str,
        status: str = "superseded",
        note: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        if status not in {"superseded", "obsolete"}:
            return self._finish("resolve", id, "status must be superseded or obsolete", max_tokens)
        try:
            event = self.store.resolve(id, status=status, note=note)  # type: ignore[arg-type]
        except KeyError:
            return self._finish("resolve", id, f"Unknown memory id `{id}`.", max_tokens)
        self.index.refresh()
        return self._finish("resolve", id, _format_event(event), max_tokens)

    def memory_stats(self, max_tokens: int | None = None) -> str:
        events = self.store.load()
        active = self.store.active()
        counts: dict[str, int] = {}
        for event in active:
            counts[event.kind] = counts.get(event.kind, 0) + 1
        lines = [
            f"events: {len(events)}",
            f"active: {len(active)}",
            *[f"{kind}: {count}" for kind, count in sorted(counts.items())],
            "",
            format_session_stats(self.telemetry.totals(), title="repomem session"),
        ]
        return self._finish("memory_stats", "", "\n".join(lines), max_tokens)

    def get_ticket_brief(self, ref: str, max_tokens: int | None = None) -> str:
        budget = _budget(max_tokens, default=600)
        text = get_ticket_brief(ref, repo=self.repo, index=self.index, max_tokens=budget)
        return self._finish("get_ticket_brief", ref, text, budget)

    def list_open_specs(
        self,
        query: str | None = None,
        limit: int = 5,
        max_tokens: int | None = None,
    ) -> str:
        budget = _budget(max_tokens, default=600)
        text = list_open_specs(repo=self.repo, query=query, limit=limit)
        return self._finish("list_open_specs", query or "", text, budget)

    def _finish(self, tool: str, target: str, text: str, max_tokens: int | None) -> str:
        budget = (
            max_tokens if isinstance(max_tokens, int) and max_tokens > 0 else _budget(max_tokens)
        )
        if tool in {"get_ticket_brief", "list_open_specs"} and max_tokens is None:
            budget = 600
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


def _budget(max_tokens: int | None, default: int = DEFAULT_MAX_TOKENS) -> int:
    if max_tokens is None:
        return default
    return max(1, min(max_tokens, HARD_MAX_TOKENS))


def _format_event(event: MemoryEvent) -> str:
    loc = ",".join([*event.paths, *event.symbols])
    suffix = f"  {loc}" if loc else ""
    return f"{event.id} [{event.kind}] {event.title}: {event.text}{suffix}"
