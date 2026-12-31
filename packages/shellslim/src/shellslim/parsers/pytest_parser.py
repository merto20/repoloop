"""Parse pytest output down to counts, failures, and file:line frames."""

from __future__ import annotations

import re

from shellslim.models import Location, ParsedOutput

SUMMARY_RE = re.compile(r"^=+\s*(?P<summary>.+?)\s*=+$")
QUIET_SUMMARY_RE = re.compile(
    r"^(?P<summary>(?:\d+ (?:failed|passed|skipped|error|errors|warnings?|xfailed|xpassed)"
    r"(?:, )?)+ in .+)$"
)
FAILED_RE = re.compile(r"^FAILED\s+(?P<node>\S+)(?:\s+-\s+(?P<reason>.*))?$")
FILE_LINE_RE = re.compile(r"^(?P<path>\S+?):(?P<line>\d+):(?:\s+in\s+(?P<func>\S+))?")
ERROR_RE = re.compile(r"^E\s+(?P<msg>.+)$")
SECTION_RE = re.compile(r"^_+\s+(?P<name>.+?)\s+_+$")


def parse_pytest(output: str, *, exit_code: int) -> ParsedOutput:
    lines = output.splitlines()
    summary = f"exit={exit_code}"
    for line in reversed(lines):
        stripped = line.strip()
        match = SUMMARY_RE.match(stripped)
        if match and " in " in match.group("summary"):
            summary = match.group("summary")
            break
        quiet = QUIET_SUMMARY_RE.match(stripped)
        if quiet:
            summary = quiet.group("summary")
            break

    failures: list[str] = []
    locations: list[Location] = []
    current_name = ""
    current_loc: Location | None = None
    current_errors: list[str] = []

    def flush() -> None:
        nonlocal current_name, current_loc, current_errors
        if not current_name and current_loc is None and not current_errors:
            return
        loc = current_loc.render() if current_loc else current_name or "unknown"
        failures.append(f"FAIL {loc} {current_name}".rstrip())
        for err in current_errors[:3]:
            failures.append(f"  {err}")
        if current_loc:
            locations.append(current_loc)
        current_name = ""
        current_loc = None
        current_errors = []

    in_failures = False
    for raw in lines:
        line = raw.rstrip()
        if _section_title(line) == "FAILURES":
            in_failures = True
            continue
        if _section_title(line) == "short test summary info":
            flush()
            in_failures = False
            continue
        if in_failures:
            section = SECTION_RE.match(line)
            if section:
                flush()
                current_name = section.group("name").strip()
                continue
            file_line = FILE_LINE_RE.match(line)
            if file_line and current_loc is None:
                current_loc = Location(file_line.group("path"), int(file_line.group("line")))
                continue
            error = ERROR_RE.match(line)
            if error:
                current_errors.append(error.group("msg").strip())
            continue
        failed = FAILED_RE.match(line)
        if failed:
            node = failed.group("node")
            reason = (failed.group("reason") or "").strip()
            path = node.split("::", 1)[0]
            locations.append(Location(path))
            label = f"FAIL {node}"
            if reason:
                label += f" - {reason}"
            if label not in failures and not any(node in item for item in failures):
                failures.append(label)

    flush()

    passed = exit_code == 0
    body = [] if passed else failures
    if passed:
        warning_count = sum(1 for line in lines if "Warning:" in line or "warnings.warn" in line)
        if warning_count:
            body.append(f"{warning_count} warning lines omitted")
    return ParsedOutput(
        category="pytest",
        summary=summary,
        body_lines=body,
        locations=_dedupe(locations),
        passed=passed,
    )


def _section_title(line: str) -> str:
    stripped = line.strip()
    if not stripped.startswith("=") or not stripped.endswith("="):
        return ""
    return stripped.strip("=").strip()


def _dedupe(locations: list[Location]) -> list[Location]:
    seen: set[tuple[str, int | None, int | None]] = set()
    unique: list[Location] = []
    for item in locations:
        key = (item.path, item.line, item.column)
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique
