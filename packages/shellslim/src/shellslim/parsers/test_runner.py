"""Parse jest/vitest/go test output with a small failure-focused summary."""

from __future__ import annotations

import re

from shellslim.models import Location, ParsedOutput
from shellslim.parsers.pytest_parser import parse_pytest

FAIL_RE = re.compile(r"^(?:FAIL|✖|x)\s+(?P<name>.+)$")
SUMMARY_RE = re.compile(r"(?P<failed>\d+) failed.*(?P<passed>\d+) passed|(?P<passed2>\d+) passed")
FILE_LINE_RE = re.compile(r"(?P<path>\S+\.(?:ts|tsx|js|jsx|go)):(?P<line>\d+)")


def parse_test_runner(output: str, *, exit_code: int, command: str = "") -> ParsedOutput:
    if "pytest" in command or "=== FAILURES" in output or "short test summary" in output:
        return parse_pytest(output, exit_code=exit_code)

    failures: list[str] = []
    locations: list[Location] = []
    summary = f"exit={exit_code}"
    for raw in output.splitlines():
        line = raw.rstrip()
        fail = FAIL_RE.match(line)
        if fail:
            failures.append(f"FAIL {fail.group('name').strip()}")
        loc = FILE_LINE_RE.search(line)
        if loc:
            locations.append(Location(loc.group("path"), int(loc.group("line"))))
        summary_match = SUMMARY_RE.search(line)
        if summary_match:
            summary = line.strip()

    body = [] if exit_code == 0 else failures[:30]
    return ParsedOutput(
        category="test",
        summary=summary,
        body_lines=body,
        locations=locations,
        passed=exit_code == 0,
    )
