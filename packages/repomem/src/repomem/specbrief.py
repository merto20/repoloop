"""Compact ticket and spec briefs from gh CLI or local Markdown."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from repomem.index import MemoryIndex
from repomem.models import MemoryEvent

_ISSUE_RE = re.compile(r"^#?(?P<num>\d+)$")
_GH_URL_RE = re.compile(
    r"https?://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/(?P<kind>issues|pull)/(?P<num>\d+)"
)
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.*\S)\s*$")
_WANTED_HEADINGS = {
    "goal",
    "goals",
    "requirements",
    "requirement",
    "non-goals",
    "non goals",
    "acceptance criteria",
    "acceptance",
    "problem",
}


def get_ticket_brief(
    ref: str,
    *,
    repo: Path,
    index: MemoryIndex,
    max_tokens: int = 600,
) -> str:
    target = ref.strip()
    if not target:
        return "Provide an issue number, GitHub URL, or local spec path."
    local = _local_spec(repo, target)
    brief = _brief_from_markdown(local) if local is not None else _brief_from_github(target)
    memories = _matching_memories(index, brief)
    if memories:
        brief = brief + "\n\nMEMORY\n" + "\n".join(_memory_line(event) for event in memories)
    return brief


def list_open_specs(
    *,
    repo: Path,
    query: str | None = None,
    limit: int = 5,
) -> str:
    items = _local_spec_summaries(repo)
    items.extend(_github_issue_summaries())
    if query:
        needle = query.lower()
        items = [item for item in items if needle in item.lower()]
    if not items:
        return "No open specs or issues found."
    return "\n".join(items[: max(1, min(limit, 20))])


def _local_spec(repo: Path, ref: str) -> Path | None:
    candidate = Path(ref)
    if not candidate.is_absolute():
        candidate = repo / ref
    if candidate.is_file():
        return candidate
    return None


def _brief_from_markdown(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    title = path.stem
    sections: dict[str, list[str]] = {}
    current = "summary"
    for line in text.splitlines():
        match = _HEADING_RE.match(line)
        if match:
            heading = match.group(2).strip()
            if match.group(1) == "#" and title == path.stem:
                title = heading
            current = heading.lower()
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(line)
    lines = [f"{path.as_posix()}", f"title: {title}", "status: local"]
    summary = _first_paragraph(sections.get("summary") or [])
    if summary:
        lines.append(summary)
    for heading, body in sections.items():
        if heading in _WANTED_HEADINGS:
            bullets = _compact_lines(body)
            if bullets:
                lines.append(heading.upper())
                lines.extend(bullets[:8])
    return "\n".join(lines)


def _brief_from_github(ref: str) -> str:
    parsed = _parse_github_ref(ref)
    if parsed is None:
        return f"Could not resolve `{ref}` as a GitHub issue, PR, or local spec."
    kind, number, repo_slug = parsed
    command = ["gh", "issue" if kind == "issues" else "pr", "view", str(number), "--json"]
    fields = "title,body,state,labels,url"
    if kind == "pull":
        fields += ",files"
    command.append(fields)
    if repo_slug:
        command.extend(["--repo", repo_slug])
    try:
        proc = subprocess.run(command, check=False, capture_output=True, text=True)
    except OSError:
        return "gh CLI is not available."
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "gh failed").strip().splitlines()
        return err[0] if err else "gh failed"
    data = json.loads(proc.stdout)
    labels = ", ".join(
        label.get("name", "") for label in data.get("labels") or [] if label.get("name")
    )
    lines = [
        data.get("url") or ref,
        f"title: {data.get('title') or ''}",
        f"status: {data.get('state') or ''}",
    ]
    if labels:
        lines.append(f"labels: {labels}")
    body = _strip_noise(str(data.get("body") or ""))
    summary = _first_paragraph(body.splitlines())
    if summary:
        lines.append(summary)
    criteria = _acceptance_from_body(body)
    if criteria:
        lines.append("ACCEPTANCE")
        lines.extend(criteria[:8])
    files = data.get("files") or []
    paths = [item.get("path") for item in files if isinstance(item, dict) and item.get("path")]
    if paths:
        lines.append("PATHS")
        lines.extend(paths[:12])
    return "\n".join(lines)


def _parse_github_ref(ref: str) -> tuple[str, int, str | None] | None:
    issue = _ISSUE_RE.match(ref)
    if issue:
        return "issues", int(issue.group("num")), None
    url = _GH_URL_RE.search(ref)
    if url:
        slug = f"{url.group('owner')}/{url.group('repo')}"
        return url.group("kind"), int(url.group("num")), slug
    return None


def _local_spec_summaries(repo: Path) -> list[str]:
    roots = [repo / "docs" / "specs", repo / "docs"]
    seen: set[Path] = set()
    items: list[str] = []
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.glob("*.md")):
            if path in seen:
                continue
            seen.add(path)
            text = path.read_text(encoding="utf-8", errors="replace")
            title = next(
                (
                    match.group(2).strip()
                    for line in text.splitlines()
                    if (match := _HEADING_RE.match(line))
                ),
                path.stem,
            )
            summary = _first_paragraph(text.splitlines())
            rel = path.relative_to(repo).as_posix()
            items.append(f"{rel}  {title}" + (f" — {summary}" if summary else ""))
    return items


def _github_issue_summaries() -> list[str]:
    try:
        proc = subprocess.run(
            ["gh", "issue", "list", "--limit", "10", "--json", "number,title,state"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return []
    if proc.returncode != 0:
        return []
    try:
        rows = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return []
    items: list[str] = []
    for row in rows:
        items.append(f"#{row.get('number')}  {row.get('title')}  [{row.get('state')}]")
    return items


def _matching_memories(index: MemoryIndex, brief: str) -> list[MemoryEvent]:
    paths = [
        line.strip() for line in brief.splitlines() if "/" in line and not line.startswith("http")
    ]
    query = " ".join(brief.split()[:12])
    hits = index.recall(query, paths=paths or None, limit=3)
    return hits[:3]


def _memory_line(event: MemoryEvent) -> str:
    return f"{event.id} [{event.kind}] {event.title}: {event.text}"


def _first_paragraph(lines: list[str]) -> str:
    collected: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if collected:
                break
            continue
        if stripped.startswith("#"):
            continue
        collected.append(stripped)
    return " ".join(collected)[:280]


def _compact_lines(lines: list[str]) -> list[str]:
    items: list[str] = []
    for line in lines:
        stripped = line.strip().lstrip("-* ").strip()
        if stripped:
            items.append(f"- {stripped}")
    return items


def _strip_noise(body: str) -> str:
    kept: list[str] = []
    for line in body.splitlines():
        stripped = line.strip()
        if stripped in {"+1", "👍"}:
            continue
        if stripped.lower().startswith("<!--"):
            continue
        kept.append(line)
    return "\n".join(kept)


def _acceptance_from_body(body: str) -> list[str]:
    lines = body.splitlines()
    capture = False
    items: list[str] = []
    for line in lines:
        match = _HEADING_RE.match(line)
        if match:
            capture = match.group(2).strip().lower() in _WANTED_HEADINGS
            continue
        if capture and line.strip():
            items.append(f"- {line.strip().lstrip('-* ').strip()}")
    return items
