"""Token estimation and budget truncation shared by workspace tools."""

from __future__ import annotations


def estimate_tokens(text: str) -> int:
    """Allow three ASCII bytes per token and count non-ASCII bytes individually."""
    size = len(text.encode("utf-8"))
    ascii_count = len(text) if text.isascii() else sum(c.isascii() for c in text)
    return size - ascii_count + (ascii_count + 2) // 3


def truncate_to_tokens(text: str, max_tokens: int, *, ellipsis: str = "…") -> str:
    """Return `text` unchanged when it fits, otherwise a prefix that fits `max_tokens`."""
    if max_tokens < 0:
        raise ValueError("max_tokens must be >= 0")
    if max_tokens == 0:
        return ""
    if estimate_tokens(text) <= max_tokens:
        return text

    ellipsis_tokens = estimate_tokens(ellipsis)
    budget = max(0, max_tokens - ellipsis_tokens)
    if budget == 0:
        return ellipsis if ellipsis_tokens <= max_tokens else ""

    low = 0
    high = len(text)
    best = ""
    while low <= high:
        mid = (low + high) // 2
        candidate = text[:mid]
        if estimate_tokens(candidate) <= budget:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    return best + ellipsis
