"""Persist full command output so truncated summaries stay recoverable."""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path


def cache_dir() -> Path:
    override = os.environ.get("SHELLSLIM_CACHE_DIR")
    if override:
        return Path(override)
    return Path.home() / ".cache" / "shellslim"


def logs_dir() -> Path:
    path = cache_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def spill_output(raw: str, *, command: str, exit_code: int) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    log_id = f"{stamp}-{uuid.uuid4().hex[:8]}"
    path = logs_dir() / f"{log_id}.log"
    header = f"# command: {command}\n# exit: {exit_code}\n\n"
    path.write_text(header + raw, encoding="utf-8")
    return path


def read_spill(log_id: str) -> str:
    path = Path(log_id)
    if not path.is_file():
        candidate = logs_dir() / log_id
        if not candidate.suffix:
            candidate = candidate.with_suffix(".log")
        path = candidate
    if not path.is_file():
        raise FileNotFoundError(f"No shellslim log found for {log_id}")
    return path.read_text(encoding="utf-8")
