"""Append-only JSONL memory store with a simple exclusive lock."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from repomem.models import KINDS, MemoryEvent, ResolveStatus
from repomem.paths import events_path


class MemoryStore:
    """Read and append `.repomem/events.jsonl`."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo.resolve()
        self.path = events_path(self.repo)

    def load(self) -> list[MemoryEvent]:
        if not self.path.is_file():
            return []
        events: list[MemoryEvent] = []
        for raw in self.path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line:
                continue
            events.append(MemoryEvent.model_validate_json(line))
        return events

    def active(self) -> list[MemoryEvent]:
        events = self.load()
        superseded = {event.supersedes for event in events if event.supersedes}
        return [
            event for event in events if event.status == "active" and event.id not in superseded
        ]

    def remember(
        self,
        *,
        kind: str,
        title: str,
        text: str,
        paths: list[str] | None = None,
        symbols: list[str] | None = None,
        tags: list[str] | None = None,
        supersedes: str | None = None,
    ) -> MemoryEvent:
        if kind not in KINDS:
            raise ValueError(f"Unsupported kind: {kind}")
        event = MemoryEvent(
            id=self._next_id(),
            ts=_now(),
            kind=kind,  # type: ignore[arg-type]
            title=title.strip(),
            text=text.strip(),
            paths=_clean(paths),
            symbols=_clean(symbols),
            tags=_clean(tags),
            supersedes=supersedes,
        )
        self._append(event)
        return event

    def resolve(
        self,
        event_id: str,
        *,
        status: ResolveStatus = "superseded",
        note: str | None = None,
    ) -> MemoryEvent:
        current = next((event for event in self.load() if event.id == event_id), None)
        if current is None:
            raise KeyError(event_id)
        event = MemoryEvent(
            id=self._next_id(),
            ts=_now(),
            kind=current.kind,
            status=status,
            title=f"Resolved {event_id}",
            text=(note or f"{event_id} marked {status}").strip(),
            paths=current.paths,
            symbols=current.symbols,
            tags=[*current.tags, "resolve"],
            supersedes=event_id,
        )
        self._append(event)
        return event

    def _next_id(self) -> str:
        return f"mem_{len(self.load()) + 1:04d}"

    def _append(self, event: MemoryEvent) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = event.model_dump_json() + "\n"
        with _locked(self.path), self.path.open("a", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())


def _clean(values: list[str] | None) -> list[str]:
    return [item.strip() for item in values or [] if item and item.strip()]


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    lock_path = path.with_suffix(path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+", encoding="utf-8")
    try:
        try:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        except ImportError:
            pass
        yield
    finally:
        try:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except ImportError:
            pass
        handle.close()
