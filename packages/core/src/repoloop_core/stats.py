"""Format session telemetry for CLI `--session` reports."""

from __future__ import annotations

from repoloop_core.telemetry import SessionTotals


def format_session_stats(totals: SessionTotals, *, title: str | None = None) -> str:
    heading = title or f"Session {totals.session_id}"
    lines = [
        heading,
        f"Calls: {totals.calls:,}",
        f"Input tokens (estimated): {totals.input_tokens:,}",
        f"Output tokens (estimated): {totals.output_tokens:,}",
        f"Truncations: {totals.truncated:,}",
        "Tools:",
    ]
    if not totals.tools:
        lines.append("  (none)")
    for tool in totals.tools:
        lines.append(
            f"  {tool.tool}: {tool.calls:,} calls, "
            f"{tool.output_tokens:,} output tokens, "
            f"{tool.truncated:,} truncations"
        )
    return "\n".join(lines)
