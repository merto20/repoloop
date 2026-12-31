"""Bound MCP response text, including separators and omission notices."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from repoloop.config import MCPConfig
from repoloop.mcp_server.telemetry import CallUsage
from repoloop_core.tokens import estimate_tokens as estimate_tokens


@lru_cache
def _counter(name: str) -> Callable[[str], int]:
    # MCP does not identify the client's model; don't fetch a vocabulary in auto mode.
    if name != "auto":
        try:
            import tiktoken

            encoding = tiktoken.get_encoding(name)
            return lambda text: len(encoding.encode_ordinary(text))
        except Exception as exc:
            logging.getLogger(__name__).warning("Cannot load %s; estimating tokens: %s", name, exc)
    return estimate_tokens


def _build_snippet(lines: list[str], body: list[str], focused: bool, keep: int) -> str:
    """Render a fenced snippet shortened to `keep` body lines."""
    if keep <= 0:
        return lines[0] + " [snippet omitted]"
    if focused:
        head = 1 if keep > 1 else 0
        kept = [*body[:head], "... [truncated]", *body[head - keep :]]
        return "\n".join([*lines[:2], *kept, "```"])
    return "\n".join([*lines[: 2 + keep], "... [truncated]", "```"])


@dataclass(frozen=True)
class ResponseBudget:
    limit: int
    count: Callable[[str], int] = estimate_tokens
    usage: CallUsage | None = None

    @classmethod
    def resolve(
        cls, config: MCPConfig, requested: int | None, usage: CallUsage | None = None
    ) -> ResponseBudget:
        value = config.default_max_tokens if requested is None else requested
        if value < 1:
            raise ValueError("max_tokens must be positive")
        return cls(min(value, config.hard_max_tokens), _counter(config.tokenizer), usage)

    def render(self, header: str, blocks: list[str], *, compact: str, separator: str = "\n") -> str:
        output, truncated = self._render(header, blocks, compact, separator)
        if self.usage:
            self.usage.session.record(self.usage, output, self.count(output), truncated)
        return output

    def render_prefix(
        self,
        header: str,
        total: int,
        build: Callable[[int], str],
        *,
        compact: str,
    ) -> str:
        """Fit the longest prefix of `total` items, where `build(n)` renders the first n."""
        if total == 0:
            return self.render(header, [build(0)], compact=compact)

        output = ""
        truncated = True
        for head in (header, compact):
            # Gallop to an upper bound so huge sources are never built or tokenized whole.
            low, high = 0, 1
            while True:
                candidate = f"{head}\n{build(high)}"
                if self.count(candidate) <= self.limit:
                    low = high
                    if high == total:
                        output = candidate
                        truncated = head != header
                        break
                    high = min(high * 2, total)
                else:
                    break
            if low == total:
                break
            while high - low > 1:
                mid = (low + high) // 2
                if self.count(f"{head}\n{build(mid)}") <= self.limit:
                    low = mid
                else:
                    high = mid
            if low:
                output = f"{head}\n{build(low)}"
                break
        else:
            output, _ = self._render(header, [build(0)], compact, "\n")

        if self.usage:
            self.usage.session.record(self.usage, output, self.count(output), truncated)
        return output

    def _fit_block(
        self, output: str, separator: str, block: str, suffix: str
    ) -> tuple[str | None, bool]:
        """Return `(new_output, was_shortened)` for `block`, binary-searching fenced snippets."""
        candidate = output + separator + block
        if self.count(candidate + suffix) <= self.limit:
            return candidate, False
        if not (block.startswith("### ") and block.endswith("\n```") and "\n```" in block):
            return None, False

        lines = block.split("\n")
        body = lines[2:-1]
        focused = "..." in body
        max_keep = len(body) - 1 if focused else max(0, len(lines) - 4)

        low, high = 0, max_keep
        best: str | None = None
        # Check whether even the 0-line `[snippet omitted]` fallback fits.
        omitted = output + separator + _build_snippet(lines, body, focused, 0)
        if self.count(omitted + suffix) <= self.limit:
            best = omitted
        else:
            return None, False

        while low < high:
            mid = (low + high + 1) // 2
            trial = output + separator + _build_snippet(lines, body, focused, mid)
            if self.count(trial + suffix) <= self.limit:
                best = trial
                low = mid
            else:
                high = mid - 1
        return best, True

    def _render(
        self, header: str, blocks: list[str], compact: str, separator: str
    ) -> tuple[str, bool]:
        """Keep a ranked prefix of complete blocks; never exempt the first result."""
        marker = "... [omitted]"
        truncated = False
        if self.count(header) > self.limit or (
            blocks and self.count(header + separator + marker) > self.limit
        ):
            header = compact
            truncated = True
        if self.count(header) > self.limit:
            for fallback in (compact.splitlines()[0], marker, "..."):
                if self.count(fallback) <= self.limit:
                    return fallback, True
            return "", True

        output = header
        for index, block in enumerate(blocks):
            more = index + 1 < len(blocks)
            suffix = separator + marker if more else ""
            fitted, shortened = self._fit_block(output, separator, block, suffix)
            if fitted is not None:
                output = fitted
                truncated = truncated or shortened
                continue
            for note in (f"... [{len(blocks) - index} omitted]", marker):
                if self.count(output + separator + note) <= self.limit:
                    return output + separator + note, True
            return output, True
        return output, truncated
