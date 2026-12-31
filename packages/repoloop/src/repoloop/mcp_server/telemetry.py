"""Local MCP session counters. Never persist input arguments or response text."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4


def summary_path(cache: Path, root: Path) -> Path:
    checkout = hashlib.sha256(bytes(root.resolve())).hexdigest()
    return cache.expanduser() / "telemetry" / f"{checkout}.json"


@dataclass
class Totals:
    calls: int = 0
    tokens: int = 0

    def add(self, tokens: int) -> None:
        self.calls += 1
        self.tokens += tokens


@dataclass
class SessionSummary:
    session: str = field(default_factory=lambda: uuid4().hex[:12])
    total: Totals = field(default_factory=Totals)
    tools: dict[str, Totals] = field(default_factory=dict)
    tasks: dict[int, Totals] = field(default_factory=dict)
    repeats: int = 0
    followups: int = 0
    truncated: int = 0
    duplicate_tokens: int = 0
    largest: list[tuple[int, int, str]] = field(default_factory=list)


_MAX_TRACKED_RESPONSES = 10_000
_MAX_TRACKED_SEEN = 5_000


class SessionUsage:
    """One toolbox lifetime. The last active process publishes its own snapshot."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.summary = SessionSummary()
        self._lock = Lock()
        self._tasks: dict[bytes, int] = {}
        self._seen: dict[bytes, set[bytes]] = {}
        self._responses: set[bytes] = set()
        self._warned = False

    def record(self, call: CallUsage, output: str, tokens: int, truncated: bool) -> None:
        # Opaque task ordinals and call numbers are sufficient for the CLI report.
        task_id, tool = call.task_id, call.tool
        task_key = hashlib.sha256((task_id or "").encode()).digest()
        digest = hashlib.sha256(output.encode()).digest()
        with self._lock:
            task = self._tasks.setdefault(task_key, len(self._tasks) + 1) if task_id else 0
            summary = self.summary
            summary.total.add(tokens)
            summary.tools.setdefault(tool, Totals()).add(tokens)
            summary.tasks.setdefault(task, Totals()).add(tokens)
            if tool != "index_status":
                key = hashlib.sha256(repr((task, tool, call.target)).encode()).digest()
                variant = hashlib.sha256(repr(call.options).encode()).digest()
                seen = self._seen.get(key)
                if seen is None:
                    if len(self._seen) >= _MAX_TRACKED_SEEN:
                        self._seen.clear()
                    seen = set()
                    self._seen[key] = seen
                if variant in seen:
                    summary.repeats += 1
                elif seen:
                    summary.followups += 1
                seen.add(variant)
            summary.truncated += int(truncated)
            if digest in self._responses:
                summary.duplicate_tokens += tokens
            if len(self._responses) >= _MAX_TRACKED_RESPONSES:
                self._responses.clear()
            self._responses.add(digest)
            summary.largest.append((tokens, summary.total.calls, tool))
            summary.largest = sorted(summary.largest, reverse=True)[:5]
            payload = json.dumps(asdict(summary))
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", dir=self.path.parent, delete_on_close=False) as tmp:
                tmp.write(payload)
                tmp.close()
                Path(tmp.name).replace(self.path)
        except OSError as exc:
            if not self._warned:
                logging.getLogger(__name__).warning("Cannot save MCP session stats: %s", exc)
                self._warned = True


@dataclass
class CallUsage:
    session: SessionUsage
    tool: str
    task_id: str | None
    target: str
    options: tuple[object, ...]


def session_report(path: Path, price: float | None) -> str:
    """Read only the latest local snapshot; no LanceDB connection required."""
    if not path.is_file():
        return "No recorded MCP session. Enable [mcp] telemetry = true and restart the server."
    data = json.loads(path.read_text(encoding="utf-8"))
    total = data["total"]
    lines = [
        f"MCP session {data['session']}",
        f"Calls: {total['calls']:,}",
        f"Response tokens (estimated): {total['tokens']:,}",
        f"Repeated requests: {data['repeats']:,} | Follow-ups: {data['followups']:,}",
        f"Budget truncations: {data['truncated']:,}",
        f"Tokens in repeated responses: {data['duplicate_tokens']:,}",
    ]
    if price is not None:
        lines.append(f"Estimated input cost (USD): ${total['tokens'] * price / 1_000_000:.6f}")
    for group in ("tools", "tasks"):
        lines.append(group.title() + ":")
        for label, counts in data[group].items():
            if group == "tasks":
                label = "unassigned" if label == "0" else f"task #{label}"
            lines.append(f"  {label}: {counts['calls']:,} calls, {counts['tokens']:,} tokens")
    lines.append("Largest responses:")
    for tokens, number, tool in data["largest"]:
        lines.append(f"  #{number} {tool}: {tokens:,} tokens")
    return "\n".join(lines)
