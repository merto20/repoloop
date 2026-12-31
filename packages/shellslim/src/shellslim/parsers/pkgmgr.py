"""Compress uv/pip/npm install output."""

from __future__ import annotations

import re

from shellslim.models import ParsedOutput

PKG_LINE_RE = re.compile(r"^\s*([+-])\s+(\S+)")
RESOLVED_RE = re.compile(r"^Resolved\s+(\d+)\s+packages?")
INSTALLED_RE = re.compile(r"^(?:Installed|Uninstalled)\s+(\d+)\s+packages?")


def parse_pkgmgr(output: str, *, exit_code: int) -> ParsedOutput:
    added: list[str] = []
    removed: list[str] = []
    resolved = ""
    counts: list[str] = []
    errors: list[str] = []
    for raw in output.splitlines():
        line = raw.rstrip()
        resolved_match = RESOLVED_RE.match(line)
        if resolved_match:
            resolved = f"resolved {resolved_match.group(1)}"
            continue
        installed_match = INSTALLED_RE.match(line)
        if installed_match:
            counts.append(line.strip())
            continue
        pkg = PKG_LINE_RE.match(line)
        if pkg:
            (added if pkg.group(1) == "+" else removed).append(pkg.group(2))
            continue
        if line.lower().startswith("error") or "ERROR" in line:
            errors.append(line)

    body: list[str] = []
    if resolved:
        body.append(resolved)
    body.extend(counts)
    if added:
        preview = ", ".join(added[:8])
        extra = f" (+{len(added) - 8} more)" if len(added) > 8 else ""
        body.append(f"added {len(added)}: {preview}{extra}")
    if removed:
        preview = ", ".join(removed[:8])
        extra = f" (+{len(removed) - 8} more)" if len(removed) > 8 else ""
        body.append(f"removed {len(removed)}: {preview}{extra}")
    body.extend(errors[:10])
    if not body:
        body = [line for line in output.splitlines() if line.strip()][:8]
    summary = "ok" if exit_code == 0 else f"exit={exit_code}"
    if added or removed:
        summary = f"+{len(added)} -{len(removed)}"
    return ParsedOutput(
        category="pkgmgr",
        summary=summary,
        body_lines=body,
        passed=exit_code == 0,
    )
