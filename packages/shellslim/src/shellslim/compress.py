"""Run commands and compress their combined output."""

from __future__ import annotations

import os
import shlex
import subprocess
import time
from dataclasses import dataclass

from repoloop_core.telemetry import SessionTelemetry
from repoloop_core.tokens import estimate_tokens, truncate_to_tokens
from shellslim.classifier import classify, split_command, unwrap_command
from shellslim.models import CompressResult, ParsedOutput
from shellslim.parsers import (
    parse_generic,
    parse_git,
    parse_linter,
    parse_pkgmgr,
    parse_pytest,
    parse_test_runner,
)
from shellslim.spill import cache_dir, spill_output

DEFAULT_MAX_TOKENS = 500


@dataclass(frozen=True)
class RunResult:
    exit_code: int
    raw: str
    compressed: CompressResult
    duration_s: float


def parse_for_command(command: str | list[str], output: str, *, exit_code: int) -> ParsedOutput:
    category = classify(command)
    parts = unwrap_command(split_command(command))
    tool = parts[0] if parts else category
    if category == "pytest":
        return parse_pytest(output, exit_code=exit_code)
    if category == "test":
        return parse_test_runner(
            output, exit_code=exit_code, command=" ".join(split_command(command))
        )
    if category == "linter":
        return parse_linter(output, exit_code=exit_code, tool=tool)
    if category == "git":
        return parse_git(output, exit_code=exit_code, command=command)
    if category == "pkgmgr":
        return parse_pkgmgr(output, exit_code=exit_code)
    return parse_generic(output, exit_code=exit_code)


def compress_output(
    command: str | list[str],
    output: str,
    *,
    exit_code: int,
    duration_s: float | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    spill: bool = True,
) -> CompressResult:
    parsed = parse_for_command(command, output, exit_code=exit_code)
    raw_tokens = estimate_tokens(output)
    saved_pct = 0
    command_text = command if isinstance(command, str) else shlex.join(command)
    header_bits = [
        f"shellslim: {parsed.category}",
        f"exit={exit_code}",
        parsed.summary,
    ]
    if duration_s is not None:
        header_bits.append(f"{duration_s:.2f}s")

    body = "\n".join(parsed.body_lines).strip()
    compact = f"[{' | '.join(header_bits)}]"
    if body:
        compact = f"{compact}\n{body}"

    truncated = False
    spill_path = None
    needs_spill = spill and (
        output.strip() != compact.strip() or estimate_tokens(compact) > max_tokens
    )
    if needs_spill:
        path = spill_output(output, command=command_text, exit_code=exit_code)
        spill_path = str(path)
        line_count = output.count("\n") + (1 if output else 0)
        compact = f"{compact}\n[full log: {spill_path} ({line_count} lines)]"

    if estimate_tokens(compact) > max_tokens:
        compact = truncate_to_tokens(compact, max_tokens)
        truncated = True

    compact_tokens = estimate_tokens(compact)
    if raw_tokens:
        saved_pct = max(0, round(100 * (1 - compact_tokens / raw_tokens)))
        compact = compact.replace(
            f"[{' | '.join(header_bits)}]",
            f"[{' | '.join([*header_bits, f'saved {saved_pct}%'])}]",
            1,
        )
        compact_tokens = estimate_tokens(compact)

    _record(
        command=command_text,
        category=parsed.category,
        raw_tokens=raw_tokens,
        compact_tokens=compact_tokens,
        truncated=truncated or bool(spill_path),
    )
    return CompressResult(
        text=compact,
        category=parsed.category,
        raw_tokens=raw_tokens,
        compact_tokens=compact_tokens,
        truncated=truncated,
        spill_path=spill_path,
        locations=tuple(parsed.locations),
    )


def run_command(
    command: str | list[str],
    *,
    cwd: str | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    shell: bool = False,
) -> RunResult:
    started = time.perf_counter()
    if shell or isinstance(command, str):
        completed = subprocess.run(
            command if isinstance(command, str) else shlex.join(command),
            cwd=cwd,
            shell=True,
            capture_output=True,
            text=True,
            check=False,
        )
    else:
        completed = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
    duration = time.perf_counter() - started
    raw = _combine(completed.stdout, completed.stderr)
    compressed = compress_output(
        command,
        raw,
        exit_code=completed.returncode,
        duration_s=duration,
        max_tokens=max_tokens,
    )
    return RunResult(
        exit_code=completed.returncode,
        raw=raw,
        compressed=compressed,
        duration_s=duration,
    )


def _combine(stdout: str, stderr: str) -> str:
    if stdout and stderr:
        if stdout.endswith("\n"):
            return stdout + stderr
        return stdout + "\n" + stderr
    return stdout or stderr


def _record(
    *,
    command: str,
    category: str,
    raw_tokens: int,
    compact_tokens: int,
    truncated: bool,
) -> None:
    session_id = os.environ.get("SHELLSLIM_SESSION_ID", "default")
    store = SessionTelemetry(cache_dir() / "telemetry.sqlite", session_id)
    store.record(
        tool="shellslim",
        operation=category,
        input_tokens=raw_tokens,
        output_tokens=compact_tokens,
        truncated=truncated,
        detail=command[:300],
    )
