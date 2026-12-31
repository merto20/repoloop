"""Compress git status, diff, and log output."""

from __future__ import annotations

import re

from shellslim.classifier import split_command, unwrap_command
from shellslim.models import ParsedOutput

DIFF_FILE_RE = re.compile(r"^diff --git a/(.+) b/(.+)$")
STATUS_FILE_RE = re.compile(
    r"^\s*(modified|new file|deleted|renamed|copied|both modified):\s+(.+)$"
)
UNTRACKED_RE = re.compile(r"^\t(.+)$")
PORCELAIN_RE = re.compile(r"^(?P<x>[ MADRCUT?!])(?P<y>[ MADRCUT?!]) (?P<path>.+)$")
SHORT_BRANCH_RE = re.compile(r"^## (?P<branch>\S+)")


def parse_git(output: str, *, exit_code: int, command: str | list[str] = "git") -> ParsedOutput:
    parts = unwrap_command(split_command(command))
    sub = parts[1] if len(parts) > 1 else ""
    if sub == "status":
        return _parse_status(output, exit_code=exit_code)
    if sub == "diff":
        return _parse_diff(output, exit_code=exit_code)
    if sub in {"log", "show"}:
        return _parse_log(output, exit_code=exit_code)
    return _parse_generic_git(output, exit_code=exit_code, sub=sub or "git")


def _parse_status(output: str, *, exit_code: int) -> ParsedOutput:
    if _is_porcelain_status(output):
        branch, staged, unstaged, untracked = _parse_porcelain_status(output)
    else:
        branch, staged, unstaged, untracked = _parse_long_status(output)
    return _status_result(branch, staged, unstaged, untracked, exit_code=exit_code)


def _is_porcelain_status(output: str) -> bool:
    saw_entry = False
    for raw in output.splitlines():
        line = raw.rstrip()
        if not line:
            continue
        if line.startswith("On branch ") or line.startswith("Changes "):
            return False
        if SHORT_BRANCH_RE.match(line) or PORCELAIN_RE.match(line):
            saw_entry = True
            continue
        return False
    return saw_entry or not output.strip()


def _parse_porcelain_status(
    output: str,
) -> tuple[str, list[str], list[str], list[str]]:
    branch = ""
    staged: list[str] = []
    unstaged: list[str] = []
    untracked: list[str] = []
    for raw in output.splitlines():
        line = raw.rstrip()
        branch_match = SHORT_BRANCH_RE.match(line)
        if branch_match:
            branch = branch_match.group("branch").split("...", 1)[0]
            continue
        match = PORCELAIN_RE.match(line)
        if not match:
            continue
        code = f"{match.group('x')}{match.group('y')}"
        path = match.group("path")
        if code == "??":
            untracked.append(path)
            continue
        if code == "!!":
            continue
        if match.group("x") not in {" ", "?"}:
            staged.append(f"{code} {path}")
        if match.group("y") not in {" ", "?"}:
            unstaged.append(f"{code} {path}")
    return branch, staged, unstaged, untracked


def _parse_long_status(output: str) -> tuple[str, list[str], list[str], list[str]]:
    branch = ""
    staged: list[str] = []
    unstaged: list[str] = []
    untracked: list[str] = []
    section = ""
    for raw in output.splitlines():
        line = raw.rstrip()
        if line.startswith("On branch "):
            branch = line.removeprefix("On branch ").strip()
            continue
        if line.startswith("Changes to be committed"):
            section = "staged"
            continue
        if line.startswith("Changes not staged"):
            section = "unstaged"
            continue
        if line.startswith("Untracked files"):
            section = "untracked"
            continue
        match = STATUS_FILE_RE.match(line)
        if match:
            target = staged if section == "staged" else unstaged
            target.append(f"{match.group(1)} {match.group(2)}")
            continue
        if section == "untracked":
            untracked_match = UNTRACKED_RE.match(raw)
            if untracked_match and not untracked_match.group(1).startswith("("):
                untracked.append(untracked_match.group(1).strip())
    return branch, staged, unstaged, untracked


def _status_result(
    branch: str,
    staged: list[str],
    unstaged: list[str],
    untracked: list[str],
    *,
    exit_code: int,
) -> ParsedOutput:
    body = [f"branch {branch or '?'}"]
    body.append(f"staged {len(staged)} | unstaged {len(unstaged)} | untracked {len(untracked)}")
    for label, items in (("staged", staged), ("unstaged", unstaged), ("untracked", untracked)):
        for item in items[:30]:
            body.append(f"  {label}: {item}")
        extra = len(items) - 30
        if extra > 0:
            body.append(f"  {label}: ... {extra} more")
    return ParsedOutput(
        category="git",
        summary=f"status | {len(staged) + len(unstaged) + len(untracked)} paths",
        body_lines=body,
        passed=exit_code == 0,
    )


def _parse_diff(output: str, *, exit_code: int) -> ParsedOutput:
    if " | " in output and "files changed" in output:
        lines = [line.rstrip() for line in output.splitlines() if line.strip()]
        return ParsedOutput(
            category="git",
            summary=lines[-1] if lines else "diff --stat",
            body_lines=lines[:40],
            passed=exit_code == 0,
        )

    files: list[str] = []
    current = ""
    plus = minus = 0
    totals: dict[str, list[int]] = {}
    for raw in output.splitlines():
        match = DIFF_FILE_RE.match(raw)
        if match:
            current = match.group(2)
            files.append(current)
            totals[current] = [0, 0]
            continue
        if not current:
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            totals[current][0] += 1
            plus += 1
        elif raw.startswith("-") and not raw.startswith("---"):
            totals[current][1] += 1
            minus += 1

    body = [f"{len(files)} files | +{plus} -{minus}"]
    for path in files[:40]:
        added, deleted = totals[path]
        body.append(f"  {path} | +{added} -{deleted}")
    extra = len(files) - 40
    if extra > 0:
        body.append(f"  ... {extra} more files")
    return ParsedOutput(
        category="git",
        summary=f"diff | {len(files)} files | +{plus} -{minus}",
        body_lines=body,
        passed=exit_code == 0,
    )


def _parse_log(output: str, *, exit_code: int) -> ParsedOutput:
    lines = [line.rstrip() for line in output.splitlines() if line.strip()]
    body = lines[:20]
    extra = len(lines) - 20
    if extra > 0:
        body.append(f"... {extra} more commits")
    return ParsedOutput(
        category="git",
        summary=f"log | {len(lines)} lines",
        body_lines=body,
        passed=exit_code == 0,
    )


def _parse_generic_git(output: str, *, exit_code: int, sub: str) -> ParsedOutput:
    lines = [line.rstrip() for line in output.splitlines() if line.strip()]
    body = lines[:15]
    extra = len(lines) - 15
    if extra > 0:
        body.append(f"... {extra} more lines")
    return ParsedOutput(
        category="git",
        summary=f"{sub} | exit={exit_code}",
        body_lines=body,
        passed=exit_code == 0,
    )
