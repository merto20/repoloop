"""Git-aware, secret-safe repository file discovery."""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath

import pathspec

from repoloop.config import DiscoveryConfig
from repoloop.git_utils import list_git_files

logger = logging.getLogger(__name__)

# Mandatory security and noise denylist that cannot be disabled.
MANDATORY_DENYLIST_PATTERNS: tuple[str, ...] = (
    # Git & internal tool directories
    ".git/",
    ".repoloop/",
    ".venv/",
    "venv/",
    "node_modules/",
    "__pycache__/",
    ".pytest_cache/",
    ".ruff_cache/",
    ".mypy_cache/",
    "dist/",
    "build/",
    "target/",
    # Secrets, keys, certificates, credentials
    ".env",
    ".env.*",
    "**/.env",
    "**/.env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.crt",
    "*.der",
    "id_rsa",
    "id_rsa.*",
    "id_ed25519",
    "id_ed25519.*",
    "id_ecdsa",
    "id_ecdsa.*",
    "**/id_rsa*",
    "**/id_ed25519*",
    "*secret*",
    "**/*secret*",
    "credentials.json",
    "**/credentials.json",
    "service-account*.json",
    "**/service-account*.json",
    ".npmrc",
    ".pypirc",
    ".netrc",
    ".aws/credentials",
    "kubeconfig",
    # Lockfiles & minified/generated bundles
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "uv.lock",
    "poetry.lock",
    "Pipfile.lock",
    "Cargo.lock",
    "go.sum",
    "composer.lock",
    "Gemfile.lock",
    "*.min.js",
    "*.min.css",
    "*.bundle.js",
    "*.map",
    # Lance & archive artifacts
    "*.lance/",
    "*.lance.tar.zst",
    "*.lance.tar.zst.age",
)

BINARY_SNIFF_BYTES = 8192


@dataclass(frozen=True)
class DiscoveredFile:
    """Metadata for a single eligible source file."""

    rel_path: str
    abs_path: Path
    sha256: str
    size_bytes: int
    line_count: int


@dataclass(frozen=True)
class ExcludedFile:
    """Audit record for a file skipped during discovery."""

    rel_path: str
    reason: str


@dataclass(frozen=True)
class DiscoveryResult:
    """Complete output of repository discovery."""

    files: list[DiscoveredFile]
    excluded: list[ExcludedFile]


def normalize_rel_path(path: Path, repo_root: Path) -> str:
    """Return POSIX repo-relative path string (never absolute or escaping root)."""
    rel = path.resolve().relative_to(repo_root.resolve())
    return PurePosixPath(*rel.parts).as_posix()


def is_binary_bytes(sample: bytes) -> bool:
    """Sniff for NUL bytes or non-UTF8 binary payloads."""
    if not sample:
        return False
    if b"\x00" in sample:
        return True
    try:
        sample.decode("utf-8")
        return False
    except UnicodeDecodeError:
        # Allow partial UTF-8 sequence at the end of a fixed-size sniff window
        for trim in (1, 2, 3):
            if len(sample) > trim:
                try:
                    sample[:-trim].decode("utf-8")
                    return False
                except UnicodeDecodeError:
                    continue
        return True


def _build_gitignore_spec(repo_root: Path) -> pathspec.PathSpec:
    gitignore = repo_root / ".gitignore"
    patterns: list[str] = []
    if gitignore.is_file():
        patterns = gitignore.read_text(encoding="utf-8", errors="ignore").splitlines()
    return pathspec.PathSpec.from_lines("gitignore", patterns)


def _walk_fallback_files(repo_root: Path) -> list[str]:
    gitignore_spec = _build_gitignore_spec(repo_root)
    rel_paths: list[str] = []
    for dirpath, dirnames, filenames in os.walk(repo_root):
        dir_rel = Path(dirpath).relative_to(repo_root)
        # Prune .git and gitignored directories early
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            if dname in {".git", ".repoloop", ".venv", "node_modules", "__pycache__"}:
                continue
            cand = (dir_rel / dname).as_posix() + "/"
            if not gitignore_spec.match_file(cand):
                kept_dirs.append(dname)
        dirnames[:] = kept_dirs
        for fname in sorted(filenames):
            rel = (dir_rel / fname).as_posix()
            if not gitignore_spec.match_file(rel):
                rel_paths.append(rel)
    return sorted(rel_paths)


@lru_cache(maxsize=32)
def _cached_denylist_spec(extra_excludes: tuple[str, ...]) -> pathspec.PathSpec:
    patterns = [*MANDATORY_DENYLIST_PATTERNS, *extra_excludes]
    return pathspec.PathSpec.from_lines("gitignore", patterns)


def _build_denylist_spec(extra_excludes: list[str]) -> pathspec.PathSpec:
    return _cached_denylist_spec(tuple(extra_excludes))


def _matches_security_basename(rel_path: str) -> bool:
    """Extra case-insensitive basename check for sensitive filenames."""
    name = PurePosixPath(rel_path).name.lower()
    if name == ".env" or name.startswith(".env."):
        return True
    return "secret" in name or name in {"credentials.json", "id_rsa", "id_ed25519", "id_ecdsa"}


def is_excluded_path(rel_path: str, config: DiscoveryConfig | None = None) -> bool:
    """Return True if `rel_path` is unsafe or matches the discovery denylist."""
    cfg = config or DiscoveryConfig()
    parts = PurePosixPath(rel_path).parts
    if not rel_path or rel_path.startswith("/") or "\\" in rel_path or ".." in parts:
        return True
    return _build_denylist_spec(cfg.extra_excludes).match_file(rel_path) or (
        _matches_security_basename(rel_path)
    )


def discover_files(
    repo_root: Path,
    config: DiscoveryConfig | None = None,
) -> DiscoveryResult:
    """Discover eligible repository files respecting .gitignore, denylist, size, and binary filters."""
    cfg = config or DiscoveryConfig()
    root = repo_root.resolve()
    deny_spec = _build_denylist_spec(cfg.extra_excludes)

    candidates = list_git_files(root, include_untracked=cfg.include_untracked)
    if candidates is None:
        candidates = _walk_fallback_files(root)

    discovered: list[DiscoveredFile] = []
    excluded: list[ExcludedFile] = []

    for raw_rel in candidates:
        rel_path = PurePosixPath(raw_rel.replace("\\", "/")).as_posix()
        while rel_path.startswith("./"):
            rel_path = rel_path[2:]
        rel_path = rel_path.lstrip("/")
        if not rel_path or rel_path.startswith("../") or rel_path == "..":
            excluded.append(ExcludedFile(rel_path=raw_rel, reason="invalid_path"))
            continue

        if deny_spec.match_file(rel_path) or _matches_security_basename(rel_path):
            excluded.append(ExcludedFile(rel_path=rel_path, reason="denylist"))
            continue

        abs_path = root / rel_path
        if abs_path.is_symlink():
            excluded.append(ExcludedFile(rel_path=rel_path, reason="symlink"))
            continue
        if not abs_path.is_file():
            excluded.append(ExcludedFile(rel_path=rel_path, reason="missing_or_not_file"))
            continue

        try:
            size_bytes = abs_path.stat().st_size
        except OSError:
            excluded.append(ExcludedFile(rel_path=rel_path, reason="stat_error"))
            continue

        if size_bytes > cfg.max_file_bytes:
            excluded.append(ExcludedFile(rel_path=rel_path, reason="exceeds_max_file_bytes"))
            continue

        try:
            raw_bytes = abs_path.read_bytes()
        except OSError:
            excluded.append(ExcludedFile(rel_path=rel_path, reason="read_error"))
            continue

        if is_binary_bytes(raw_bytes[:BINARY_SNIFF_BYTES]):
            excluded.append(ExcludedFile(rel_path=rel_path, reason="binary"))
            continue

        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        line_count = raw_bytes.count(b"\n") + (
            1 if raw_bytes and not raw_bytes.endswith(b"\n") else 0
        )
        discovered.append(
            DiscoveredFile(
                rel_path=rel_path,
                abs_path=abs_path,
                sha256=sha256,
                size_bytes=size_bytes,
                line_count=line_count,
            )
        )

    logger.debug(
        "Discovered %d eligible files (%d excluded) under %s",
        len(discovered),
        len(excluded),
        root,
    )
    return DiscoveryResult(files=discovered, excluded=excluded)
