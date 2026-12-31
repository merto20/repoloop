"""Shared sessionattach target, handle, and error types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Kind = Literal["chrome", "tmux", "db", "dap"]
KINDS: tuple[Kind, ...] = ("chrome", "tmux", "db", "dap")


class SessionAttachError(Exception):
    """Fail-closed attach or action error with a user-facing message."""


@dataclass(frozen=True)
class Target:
    kind: Kind
    target_id: str
    title: str
    detail: str = ""


@dataclass
class LiveSession:
    handle: str
    kind: Kind
    target_id: str
    state: Any = None
    extras: dict[str, Any] = field(default_factory=dict)
