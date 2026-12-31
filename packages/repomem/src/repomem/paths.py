"""Repo memory and cache paths."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path


def events_path(repo: Path) -> Path:
    return repo.resolve() / ".repomem" / "events.jsonl"


def cache_dir(repo: Path) -> Path:
    override = os.environ.get("REPOMEM_CACHE_DIR")
    root = Path(override).expanduser() if override else Path.home() / ".cache" / "repomem"
    digest = hashlib.sha256(str(repo.resolve()).encode("utf-8")).hexdigest()[:16]
    return root / digest


def index_path(repo: Path) -> Path:
    return cache_dir(repo) / "index.sqlite"


def telemetry_path(repo: Path) -> Path:
    return cache_dir(repo) / "telemetry.sqlite"
