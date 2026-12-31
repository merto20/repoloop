"""Fallback compressor: keep head and tail, drop repeated blank lines."""

from __future__ import annotations

from shellslim.models import ParsedOutput

HEAD_LINES = 12
TAIL_LINES = 12


def parse_generic(output: str, *, exit_code: int) -> ParsedOutput:
    lines = [line.rstrip() for line in output.splitlines()]
    compact: list[str] = []
    blank = 0
    for line in lines:
        if not line:
            blank += 1
            if blank > 1:
                continue
        else:
            blank = 0
        compact.append(line)

    omitted = 0
    if len(compact) > HEAD_LINES + TAIL_LINES:
        omitted = len(compact) - HEAD_LINES - TAIL_LINES
        compact = [
            *compact[:HEAD_LINES],
            f"... [{omitted} lines omitted]",
            *compact[-TAIL_LINES:],
        ]

    summary = f"exit={exit_code} | {len(lines)} lines"
    if omitted:
        summary += f" | omitted {omitted}"
    return ParsedOutput(
        category="generic",
        summary=summary,
        body_lines=compact,
        passed=exit_code == 0,
    )
