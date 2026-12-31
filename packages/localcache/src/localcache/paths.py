"""Cache and environment paths for localcache."""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_SESSION_TTL_SECS = 3600.0


def cache_dir() -> Path:
    override = os.environ.get("LOCALCACHE_CACHE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cache" / "localcache"


def blobs_dir() -> Path:
    return cache_dir() / "blobs"


def index_path() -> Path:
    return cache_dir() / "index.sqlite"


def telemetry_path() -> Path:
    return cache_dir() / "telemetry.sqlite"


def session_ttl_secs() -> float:
    raw = os.environ.get("LOCALCACHE_SESSION_TTL_SECS")
    if raw is None or raw == "":
        return DEFAULT_SESSION_TTL_SECS
    return float(raw)
