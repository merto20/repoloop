"""Summarize working-tree changes against a Git revision."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from repoloop.config import DiscoveryConfig
from repoloop.discovery import is_excluded_path
from repoloop.git_utils import DirtyStatus, get_dirty_status
from repoloop.parsing.extractor import ExtractedSymbol, extract_file

_SAFE_REV = re.compile(r"^[A-Za-z0-9_./^~-]+$")


def resolve_revision(repo_root: Path, since: str) -> str | None:
    """Return a verified commit SHA, or None if `since` is not a safe revision."""
    if not since or since.startswith("-") or not _SAFE_REV.fullmatch(since):
        return None
    proc = subprocess.run(
        ["git", "--no-pager", "rev-parse", "--verify", f"{since}^{{commit}}"],
        cwd=str(repo_root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    sha = proc.stdout.strip()
    if proc.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        return None
    return sha


def changed_files(
    repo_root: Path, since_sha: str, *, dirty: DirtyStatus | None = None
) -> list[tuple[str, str]]:
    """Return (status, path) for files that differ between `since_sha` and the working tree."""
    proc = subprocess.run(
        ["git", "--no-pager", "diff", "--name-status", "-z", since_sha],
        cwd=str(repo_root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    found: list[tuple[str, str]] = []
    if proc.returncode == 0:
        parts = [p for p in proc.stdout.split("\0") if p]
        i = 0
        while i < len(parts):
            status = parts[i][0]
            i += 1
            if status in {"R", "C"} and i + 1 < len(parts):
                found.append(("D", parts[i]))
                found.append(("A", parts[i + 1]))
                i += 2
                continue
            if i < len(parts):
                found.append((status if status in {"A", "D", "M"} else "M", parts[i]))
                i += 1
    status_info = dirty if dirty is not None else get_dirty_status(repo_root)
    known = {path for _, path in found}
    for path in sorted(status_info.untracked):
        if path not in known:
            found.append(("A", path))
    return found


def read_revision_text(repo_root: Path, sha: str, rel_path: str, max_bytes: int) -> str | None:
    spec = f"{sha}:{rel_path}"
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1"}
    try:
        size_proc = subprocess.run(
            ["git", "--no-pager", "cat-file", "-s", spec],
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=10,
            env=env,
        )
        if size_proc.returncode != 0:
            return None
        size = int(size_proc.stdout.strip())
        if size > max_bytes:
            return None
        proc = subprocess.run(
            ["git", "--no-pager", "cat-file", "blob", spec],
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=10,
            env=env,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or len(proc.stdout) > max_bytes:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def read_worktree_text(repo_root: Path, rel_path: str, max_bytes: int) -> str | None:
    root = repo_root.resolve()
    path = root / rel_path
    try:
        if path.resolve() != path or not path.is_file() or path.stat().st_size > max_bytes:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except (OSError, RuntimeError):
        return None


def symbols_in(rel_path: str, text: str | None) -> list[ExtractedSymbol]:
    if not text:
        return []
    return extract_file(rel_path, text).symbols


def symbol_changes(rel_path: str, before: str | None, after: str | None) -> list[str]:
    """Describe added, removed, and modified symbols between two file versions."""
    before_lines = before.splitlines() if before else []
    after_lines = after.splitlines() if after else []

    old_by_name: dict[str, list[ExtractedSymbol]] = {}
    for sym in symbols_in(rel_path, before):
        old_by_name.setdefault(sym.qualified_name, []).append(sym)
    new_by_name: dict[str, list[ExtractedSymbol]] = {}
    for sym in symbols_in(rel_path, after):
        new_by_name.setdefault(sym.qualified_name, []).append(sym)

    events: list[tuple[int, str]] = []
    for name in set(old_by_name) | set(new_by_name):
        old_list = old_by_name.get(name, [])
        new_list = new_by_name.get(name, [])
        paired = min(len(old_list), len(new_list))
        for prev, cur in zip(old_list[:paired], new_list[:paired], strict=True):
            before_body = "\n".join(before_lines[prev.start_line - 1 : prev.end_line])
            after_body = "\n".join(after_lines[cur.start_line - 1 : cur.end_line])
            if prev.signature != cur.signature or before_body != after_body:
                events.append((cur.start_line, f"~ {name} L{cur.start_line}-{cur.end_line}"))
        for sym in new_list[paired:]:
            events.append((sym.start_line, f"+ {name} L{sym.start_line}-{sym.end_line}"))
        for sym in old_list[paired:]:
            events.append((sym.start_line, f"- {name} L{sym.start_line}-{sym.end_line}"))
    events.sort(key=lambda item: (item[0], item[1]))
    return [line for _, line in events]


def all_file_hunks(repo_root: Path, since_sha: str, *, limit: int = 12) -> dict[str, list[str]]:
    """Collect `@@` diff headers per file in a single `git diff -U0` call."""
    proc = subprocess.run(
        ["git", "--no-pager", "diff", "-U0", "--no-ext-diff", since_sha],
        cwd=str(repo_root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    if proc.returncode != 0:
        return {}
    grouped: dict[str, list[str]] = {}
    current: str | None = None
    for line in proc.stdout.splitlines():
        if line.startswith("diff --git "):
            current = None
        elif line.startswith("+++ b/"):
            current = line[6:]
            grouped.setdefault(current, [])
        elif line.startswith("--- a/") and current is None:
            # Deleted files have `+++ /dev/null`; key them by the `--- a/` path.
            current = line[6:]
            grouped.setdefault(current, [])
        elif line.startswith("@@") and current is not None:
            grouped[current].append(line)
    out: dict[str, list[str]] = {}
    for path, hunks in grouped.items():
        extra = len(hunks) - limit
        kept = hunks[:limit]
        if extra > 0:
            kept.append(f"... [{extra} more hunks]")
        out[path] = kept
    return out


def file_hunks(repo_root: Path, since_sha: str, rel_path: str, *, limit: int = 12) -> list[str]:
    proc = subprocess.run(
        ["git", "--no-pager", "diff", "-U0", since_sha, "--", rel_path],
        cwd=str(repo_root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if proc.returncode != 0:
        return []
    hunks = [line for line in proc.stdout.splitlines() if line.startswith("@@")]
    extra = len(hunks) - limit
    kept = hunks[:limit]
    if extra > 0:
        kept.append(f"... [{extra} more hunks]")
    return kept


def allowed_change(rel_path: str, config: DiscoveryConfig) -> bool:
    return not is_excluded_path(rel_path, config)
