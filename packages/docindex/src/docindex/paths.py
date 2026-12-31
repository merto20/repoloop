"""Cache and environment paths for the global docindex registry."""

from __future__ import annotations

import os
from pathlib import Path


def cache_dir() -> Path:
    override = os.environ.get("DOCINDEX_CACHE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cache" / "docindex"


def registry_path() -> Path:
    return cache_dir() / "registry.sqlite"


def telemetry_path() -> Path:
    return cache_dir() / "telemetry.sqlite"
