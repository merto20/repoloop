"""Reject payloads that should never land in the local cache."""

from __future__ import annotations

import re

from localcache.models import LocalCacheError

_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_AWS_KEY = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_ENV_ASSIGN = re.compile(r"^[A-Z_][A-Z0-9_]*=", re.MULTILINE)
_BLOCKED_SOURCES = frozenset({"env", "environ", "printenv", "transcript", "chat"})


def reject_unsafe(text: str, source: str) -> None:
    label = source.strip().lower()
    if label in _BLOCKED_SOURCES:
        raise LocalCacheError(
            f"Refusing to cache source `{source}`. Do not store secrets, env dumps, or transcripts."
        )
    if _PRIVATE_KEY.search(text) or _AWS_KEY.search(text):
        raise LocalCacheError("Refusing to cache secret material.")
    env_lines = _ENV_ASSIGN.findall(text)
    nonempty = [line for line in text.splitlines() if line.strip()]
    if len(env_lines) >= 8 and nonempty and len(env_lines) >= max(8, len(nonempty) // 2):
        raise LocalCacheError("Refusing to cache an environment dump.")
