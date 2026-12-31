"""Git working-tree staleness and commit-drift detection against indexed meta."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from repoloop.git_utils import (
    DirtyStatus,
    get_commit_distance,
    get_dirty_status,
    get_repo_info,
    get_status_snapshot,
)
from repoloop.storage.schemas import MetaRecord


@dataclass(frozen=True)
class StalenessReport:
    """Comparison of local repository HEAD and working tree vs indexed snapshot."""

    state: Literal["synced", "dirty", "stale", "diverged", "unknown"]
    indexed_commit: str
    local_head: str
    local_branch: str
    commits_ahead: int | None
    commits_behind: int | None
    dirty_status: DirtyStatus

    @property
    def warning(self) -> str | None:
        if self.state == "synced":
            return None
        parts: list[str] = []
        if self.indexed_commit != self.local_head:
            dist = ""
            if self.commits_ahead is not None and self.commits_behind is not None:
                dist = f" (local HEAD is {self.commits_ahead} ahead, {self.commits_behind} behind)"
            parts.append(
                f"Index commit {self.indexed_commit[:10]} differs from local HEAD {self.local_head[:10]}{dist}."
            )
        if self.dirty_status.is_dirty:
            parts.append(
                f"Working tree has {len(self.dirty_status.all_dirty)} dirty/untracked file(s)."
            )
        return " ".join(parts) if parts else None

    def flag_dirty(self, rel_paths: list[str]) -> list[str]:
        """Return subset of `rel_paths` that are locally modified, untracked, or deleted."""
        dirty = self.dirty_status.all_dirty
        return sorted({p for p in rel_paths if p in dirty})


def check_staleness(repo_root: Path, meta: MetaRecord) -> StalenessReport:
    """Compare local git HEAD and working tree status against `meta.commit_sha`."""
    snapshot = get_status_snapshot(repo_root)
    if snapshot is not None:
        local_head, local_branch, dirty = snapshot
        root = repo_root
    else:
        info = get_repo_info(repo_root)
        local_head, local_branch = info.commit_sha, info.branch
        dirty = get_dirty_status(info.root)
        root = info.root

    if local_head == "uncommitted" or meta.commit_sha == "uncommitted":
        state: Literal["synced", "dirty", "stale", "diverged", "unknown"] = (
            "dirty" if dirty.is_dirty else "unknown"
        )
        return StalenessReport(
            state=state,
            indexed_commit=meta.commit_sha,
            local_head=local_head,
            local_branch=local_branch,
            commits_ahead=None,
            commits_behind=None,
            dirty_status=dirty,
        )

    if local_head == meta.commit_sha:
        return StalenessReport(
            state="dirty" if dirty.is_dirty else "synced",
            indexed_commit=meta.commit_sha,
            local_head=local_head,
            local_branch=local_branch,
            commits_ahead=0,
            commits_behind=0,
            dirty_status=dirty,
        )

    dist = get_commit_distance(root, meta.commit_sha, "HEAD")
    if dist is None:
        return StalenessReport(
            state="diverged",
            indexed_commit=meta.commit_sha,
            local_head=local_head,
            local_branch=local_branch,
            commits_ahead=None,
            commits_behind=None,
            dirty_status=dirty,
        )

    ahead, behind = dist
    state = "diverged" if (ahead > 0 and behind > 0) else "stale"
    return StalenessReport(
        state=state,
        indexed_commit=meta.commit_sha,
        local_head=local_head,
        local_branch=local_branch,
        commits_ahead=ahead,
        commits_behind=behind,
        dirty_status=dirty,
    )
