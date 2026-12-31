"""Cache and environment paths for sessionattach."""

from __future__ import annotations

import os
from pathlib import Path


def cache_dir() -> Path:
    override = os.environ.get("SESSIONATTACH_CACHE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cache" / "sessionattach"


def telemetry_path() -> Path:
    return cache_dir() / "telemetry.sqlite"
