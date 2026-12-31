"""CLI for running commands through shellslim."""

from __future__ import annotations

import argparse
import sys

from repoloop_core.stats import format_session_stats
from repoloop_core.telemetry import SessionTelemetry
from shellslim.compress import DEFAULT_MAX_TOKENS, compress_output, run_command
from shellslim.spill import cache_dir, read_spill


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help"}:
        _print_help()
        return 0
    if args[0] == "stats":
        return _stats(args[1:])
    if args[0] == "log":
        return _log(args[1:])
    if args[0] == "diff":
        return _diff(args[1:])
    if args[0] == "run":
        args = args[1:]
    return _run(args)


def _print_help() -> None:
    print(
        "Usage:\n"
        "  shellslim [--max-tokens N] [--shell] -- <command...>\n"
        "  shellslim run [--max-tokens N] -- <command...>\n"
        "  shellslim diff -- <command...>\n"
        "  shellslim stats [--session]\n"
        "  shellslim log <id>\n"
    )


def _split_command(args: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(prog="shellslim", add_help=False)
    parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    parser.add_argument("--shell", action="store_true")
    parser.add_argument("--cwd")
    if "--" in args:
        index = args.index("--")
        ns = parser.parse_args(args[:index])
        command = args[index + 1 :]
    else:
        ns, command = parser.parse_known_args(args)
    return ns, command


def _run(args: list[str]) -> int:
    ns, command = _split_command(args)
    if not command:
        _print_help()
        return 2
    result = run_command(
        command if not ns.shell else " ".join(command),
        cwd=ns.cwd,
        max_tokens=ns.max_tokens,
        shell=ns.shell or _needs_shell(command),
    )
    print(result.compressed.text)
    return result.exit_code


def _diff(args: list[str]) -> int:
    ns, command = _split_command(args)
    if not command:
        _print_help()
        return 2
    result = run_command(
        command if not ns.shell else " ".join(command),
        cwd=ns.cwd,
        max_tokens=ns.max_tokens,
        shell=ns.shell or _needs_shell(command),
    )
    print("===== RAW =====")
    print(result.raw.rstrip())
    print("===== COMPACT =====")
    print(result.compressed.text)
    print(
        f"===== TOKENS raw={result.compressed.raw_tokens} "
        f"compact={result.compressed.compact_tokens} ====="
    )
    return result.exit_code


def _stats(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="shellslim stats")
    parser.add_argument("--session", action="store_true")
    parser.parse_args(args)
    store = SessionTelemetry(cache_dir() / "telemetry.sqlite", "default")
    print(format_session_stats(store.totals(), title="shellslim session"))
    return 0


def _log(args: list[str]) -> int:
    if not args:
        print("usage: shellslim log <id>", file=sys.stderr)
        return 2
    try:
        print(read_spill(args[0]), end="")
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


def _needs_shell(command: list[str]) -> bool:
    joined = " ".join(command)
    return any(token in joined for token in ("&&", "||", "|", ";", ">", "<"))


def compress_text_for_tests(command: str, output: str, exit_code: int) -> str:
    return compress_output(command, output, exit_code=exit_code, spill=False).text
