"""In-memory record of source lines already returned to an agent session."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field


def line_digest(text: str) -> bytes:
    return hashlib.blake2b(text.encode("utf-8"), digest_size=8).digest()


@dataclass
class _Session:
    touched: float
    lines: dict[str, dict[int, bytes]] = field(default_factory=dict)


class SeenStore:
    """Track delivered lines per session. Expired sessions are dropped on access."""

    def __init__(self, ttl_secs: float) -> None:
        self._ttl = ttl_secs
        self._sessions: dict[str, _Session] = {}

    def _session(self, session_id: str) -> _Session:
        now = time.monotonic()
        expired = [key for key, item in self._sessions.items() if now - item.touched > self._ttl]
        for key in expired:
            del self._sessions[key]
        session = self._sessions.get(session_id)
        if session is None:
            session = _Session(touched=now)
            self._sessions[session_id] = session
        else:
            session.touched = now
        return session

    def reset(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def unseen(
        self, session_id: str, rel_path: str, start_line: int, lines: list[str]
    ) -> list[bool]:
        known = self._session(session_id).lines.get(rel_path, {})
        return [
            known.get(start_line + offset) != line_digest(line) for offset, line in enumerate(lines)
        ]

    def remember(self, session_id: str, rel_path: str, start_line: int, lines: list[str]) -> None:
        known = self._session(session_id).lines.setdefault(rel_path, {})
        for offset, line in enumerate(lines):
            known[start_line + offset] = line_digest(line)

    def remember_pairs(self, session_id: str, rel_path: str, pairs: list[tuple[int, str]]) -> None:
        known = self._session(session_id).lines.setdefault(rel_path, {})
        for lineno, line in pairs:
            known[lineno] = line_digest(line)
