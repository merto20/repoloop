"""Session flags for edit tracking used by reflect hooks."""

from __future__ import annotations

from pathlib import Path

from repomem.paths import cache_dir


def edit_flag_path(repo: Path) -> Path:
    return cache_dir(repo) / "edit.flag"


def mark_edited(repo: Path) -> Path:
    path = edit_flag_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("1\n", encoding="utf-8")
    return path


def edit_flag_set(repo: Path) -> bool:
    return edit_flag_path(repo).is_file()


def clear_edit_flag(repo: Path) -> bool:
    path = edit_flag_path(repo)
    if not path.is_file():
        return False
    path.unlink()
    return True
