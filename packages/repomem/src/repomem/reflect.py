"""Filter and persist end-of-turn reflection notes."""

from __future__ import annotations

from repomem.models import KINDS, MemoryEvent
from repomem.store import MemoryStore

MIN_TEXT_CHARS = 24


def reflect_note(
    store: MemoryStore,
    *,
    kind: str,
    title: str,
    text: str,
    paths: list[str] | None = None,
    symbols: list[str] | None = None,
    tags: list[str] | None = None,
) -> tuple[MemoryEvent | None, str]:
    clean_title = title.strip()
    clean_text = text.strip()
    if kind not in KINDS:
        return None, f"Unsupported kind: {kind}"
    if not clean_title or len(clean_text) < MIN_TEXT_CHARS:
        return None, "Skipped trivial reflection note."
    active_titles = {event.title.strip().casefold() for event in store.active()}
    if clean_title.casefold() in active_titles:
        return None, f"Skipped duplicate title `{clean_title}`."
    event = store.remember(
        kind=kind,
        title=clean_title,
        text=clean_text,
        paths=paths,
        symbols=symbols,
        tags=[*(tags or []), "reflect"],
    )
    return event, f"Remembered {event.id}"
