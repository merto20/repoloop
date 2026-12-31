"""Backend protocol shared by Chrome, tmux, DB, and DAP adapters."""

from __future__ import annotations

from typing import Any, Protocol

from sessionattach.models import Kind, Target


class SessionBackend(Protocol):
    kind: Kind

    def list_targets(self) -> list[Target]: ...

    def attach(self, target_id: str) -> Any: ...

    def detach(self, state: Any) -> None: ...

    def check_ready(self, state: Any) -> str: ...
