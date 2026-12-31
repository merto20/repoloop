"""Classify shell commands so the matching compressor can run."""

from __future__ import annotations

import shlex
from pathlib import Path

WRAPPERS = {
    "uv",
    "uvx",
    "poetry",
    "pipenv",
    "pdm",
    "hatch",
    "npx",
    "pnpm",
    "npm",
    "yarn",
    "bun",
    "bundle",
    "pip",
    "pip3",
}

UV_RUN_FLAGS_WITH_VALUE = {
    "--package",
    "--extra",
    "--directory",
    "--project",
    "--python",
    "--with",
    "--group",
    "--no-group",
    "--only-group",
}

PYTEST_NAMES = {"pytest", "py.test"}
LINTER_NAMES = {
    "ruff",
    "pyright",
    "mypy",
    "tsc",
    "eslint",
    "biome",
    "prettier",
}
TEST_NAMES = {"pytest", "py.test", "jest", "vitest", "mocha"}
PKG_NAMES = {"uv", "pip", "pip3", "npm", "pnpm", "yarn", "bun"}
GIT_NAMES = {"git"}

WRAP_CATEGORIES = {"pytest", "linter", "git", "pkgmgr", "test"}


def split_command(command: str | list[str]) -> list[str]:
    if isinstance(command, list):
        return [part for part in command if part]
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def unwrap_command(parts: list[str]) -> list[str]:
    remaining = list(parts)
    while remaining:
        name = Path(remaining[0]).name
        if (
            name in {"uv", "poetry", "pdm", "hatch", "pipenv"}
            and len(remaining) >= 2
            and remaining[1] == "run"
        ):
            remaining = remaining[2:]
            while remaining and remaining[0].startswith("-"):
                flag = remaining[0]
                remaining = remaining[1:]
                if flag in UV_RUN_FLAGS_WITH_VALUE and remaining:
                    remaining = remaining[1:]
            continue
        if name in WRAPPERS and len(remaining) >= 2 and remaining[1] in {"exec", "x", "dlx"}:
            remaining = remaining[2:]
            continue
        if name in {"npx", "bunx"}:
            remaining = remaining[1:]
            continue
        if name in {"python", "python3"} and len(remaining) >= 3 and remaining[1] == "-m":
            remaining = remaining[2:]
            continue
        break
    return remaining


def classify(command: str | list[str]) -> str:
    parts = unwrap_command(split_command(command))
    if not parts:
        return "generic"
    name = Path(parts[0]).name
    if name in PYTEST_NAMES or (name in TEST_NAMES):
        return "pytest" if name in PYTEST_NAMES else "test"
    if name in LINTER_NAMES:
        return "linter"
    if name in GIT_NAMES:
        return "git"
    if name in PKG_NAMES:
        # `uv run pytest` is unwrapped above; leftover `uv sync` is a package manager.
        return "pkgmgr"
    if name == "cargo" and len(parts) > 1 and parts[1] in {"test", "clippy", "check"}:
        return "test" if parts[1] == "test" else "linter"
    if name == "go" and len(parts) > 1 and parts[1] == "test":
        return "test"
    return "generic"


def should_wrap(command: str | list[str]) -> bool:
    parts = split_command(command)
    if not parts:
        return False
    if Path(parts[0]).name in {"shellslim"}:
        return False
    if any(Path(part).name == "shellslim" for part in parts[:4]):
        return False
    raw = command if isinstance(command, str) else " ".join(parts)
    if any(token in raw for token in ("&&", "||", ";", "|")):
        return False
    return classify(parts) in WRAP_CATEGORIES
