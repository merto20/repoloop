"""Parse ruff, pyright, tsc, and similar linter output."""

from __future__ import annotations

import re
from collections import defaultdict

from shellslim.models import Location, ParsedOutput

RUFF_CODE_RE = re.compile(r"^(?P<code>[A-Z]+[0-9]+)\b(?P<fix>\s+\[\*\])?\s+(?P<msg>.+)$")
RUFF_LOC_RE = re.compile(r"^\s*-->\s+(?P<path>.+?):(?P<line>\d+):(?P<col>\d+)\s*$")
PYRIGHT_RE = re.compile(
    r"^\s*(?P<path>.+?):(?P<line>\d+):(?P<col>\d+)\s+-\s+"
    r"(?P<level>error|warning|information):\s+(?P<msg>.+)$"
)
TSC_RE = re.compile(
    r"^(?P<path>.+?)\((?P<line>\d+),(?P<col>\d+)\):\s+"
    r"(?P<level>error|warning)\s+(?P<code>TS\d+):\s+(?P<msg>.+)$"
)
FOUND_RE = re.compile(r"^Found (?P<count>\d+) errors?")
PYRIGHT_SUMMARY_RE = re.compile(r"^(?P<errors>\d+) errors?, (?P<warnings>\d+) warnings?")


def parse_linter(output: str, *, exit_code: int, tool: str = "linter") -> ParsedOutput:
    lines = output.splitlines()
    grouped: dict[str, list[str]] = defaultdict(list)
    locations: list[Location] = []
    pending_code = ""
    pending_msg = ""

    for raw in lines:
        line = raw.rstrip()
        ruff_code = RUFF_CODE_RE.match(line)
        if ruff_code:
            pending_code = ruff_code.group("code")
            pending_msg = ruff_code.group("msg").strip()
            continue
        ruff_loc = RUFF_LOC_RE.match(line)
        if ruff_loc:
            loc = Location(
                ruff_loc.group("path"),
                int(ruff_loc.group("line")),
                int(ruff_loc.group("col")),
            )
            locations.append(loc)
            label = f"{pending_code} {pending_msg}".strip() or "issue"
            grouped[loc.path].append(f"  {loc.render()} {label}")
            pending_code = ""
            pending_msg = ""
            continue
        pyright = PYRIGHT_RE.match(line)
        if pyright:
            loc = Location(
                pyright.group("path"),
                int(pyright.group("line")),
                int(pyright.group("col")),
            )
            locations.append(loc)
            grouped[loc.path].append(
                f"  {loc.render()} {pyright.group('level')}: {pyright.group('msg').strip()}"
            )
            continue
        if grouped and line.startswith("  ") and locations:
            grouped[locations[-1].path][-1] += f" {line.strip()}"
            continue
        tsc = TSC_RE.match(line)
        if tsc:
            loc = Location(tsc.group("path"), int(tsc.group("line")), int(tsc.group("col")))
            locations.append(loc)
            grouped[loc.path].append(
                f"  {loc.render()} {tsc.group('code')}: {tsc.group('msg').strip()}"
            )

    summary = f"exit={exit_code}"
    for line in reversed(lines):
        found = FOUND_RE.match(line.strip())
        if found:
            summary = f"{found.group('count')} errors"
            break
        py_sum = PYRIGHT_SUMMARY_RE.match(line.strip())
        if py_sum:
            summary = f"{py_sum.group('errors')} errors, {py_sum.group('warnings')} warnings"
            break
        if "All checks passed" in line:
            summary = "all checks passed"
            break

    body: list[str] = []
    if exit_code == 0 and not grouped:
        return ParsedOutput(
            category="linter",
            summary=summary if summary != f"exit={exit_code}" else f"{tool} passed",
            passed=True,
        )

    for path, issues in grouped.items():
        body.append(f"{path} ({len(issues)})")
        body.extend(issues[:20])
        extra = len(issues) - 20
        if extra > 0:
            body.append(f"  ... {extra} more")
    if not body:
        body = [line for line in lines if line.strip()][:20]
    return ParsedOutput(
        category="linter",
        summary=summary,
        body_lines=body,
        locations=locations,
        passed=exit_code == 0,
    )
