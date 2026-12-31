"""Bring a local index up to date with git HEAD before query or MCP startup."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from repoloop.config import RepoLoopConfig
from repoloop.embeddings.base import Embedder
from repoloop.git_utils import get_repo_info
from repoloop.storage.builder import BuildReport, build_index, connect_lancedb
from repoloop.storage.schemas import MetaRecord, get_latest_meta
from repoloop.storage.staleness import StalenessReport, check_staleness
from repoloop.sync.cache import SnapshotCache

EnsureAction = Literal["built_full", "built_incremental", "current", "dirty"]


@dataclass(frozen=True)
class EnsureResult:
    """Outcome of making the local index match the current commit when it is safe to do so."""

    action: EnsureAction
    db_uri: str
    staleness: StalenessReport | None
    build: BuildReport | None

    @property
    def summary(self) -> str:
        if self.action == "built_full" and self.build is not None:
            return (
                f"Built (full) {self.db_uri} @ {self.build.meta.commit_sha[:12]} "
                f"files={self.build.files_total}"
            )
        if self.action == "built_incremental" and self.build is not None:
            return (
                f"Built (incremental) {self.db_uri} @ {self.build.meta.commit_sha[:12]} "
                f"added={self.build.files_added} modified={self.build.files_modified} "
                f"deleted={self.build.files_deleted}"
            )
        if self.action == "dirty" and self.staleness is not None:
            dirty_count = len(self.staleness.dirty_status.all_dirty)
            return (
                f"Index matches HEAD {self.staleness.local_head[:12]}; "
                f"skipped rebuild with {dirty_count} dirty/untracked file(s)."
            )
        head = self.staleness.local_head[:12] if self.staleness is not None else "unknown"
        return f"Index already current at {self.db_uri} @ {head}."


def resolve_ensure_db_uri(
    repo_root: Path,
    config: RepoLoopConfig,
    repo_id: str,
    db_uri: str | Path | None = None,
) -> str:
    """Return the local LanceDB URI that query/MCP readers will open.

    Mode A remote URIs are never written here; `ensure` updates the local staging
    directory instead. Mode B prefers an active pulled snapshot, then local staging.
    """
    if db_uri is not None:
        return str(db_uri)
    if config.mode == "direct":
        local_path = config.effective_local_db_path(repo_root, repo_id)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        return str(local_path)

    cache = SnapshotCache(config.cache.dir, max_snapshots=config.cache.max_snapshots)
    cached = cache.get_active_snapshot_dir(repo_id)
    if cached is not None:
        return str(cached)

    local_path = config.effective_local_db_path(repo_root, repo_id)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    return str(local_path)


def _index_meta(db_uri: str, config: RepoLoopConfig) -> MetaRecord | None:
    path = Path(db_uri)
    if "://" not in db_uri and not path.exists():
        return None
    opts = (
        config.storage.resolved_storage_options()
        if db_uri.startswith(("s3://", "gs://", "az://"))
        else None
    )
    db = connect_lancedb(db_uri, storage_options=opts)
    return get_latest_meta(db)


def ensure_index(
    repo_root: Path,
    config: RepoLoopConfig,
    *,
    db_uri: str | Path | None = None,
    embedder: Embedder | None = None,
) -> EnsureResult:
    """Create or incrementally update the local index when HEAD has moved.

    Missing indexes get a full build. A matching HEAD skips rebuild, including when
    the working tree is dirty: dirty files are read live by MCP source tools.
    """
    root = repo_root.resolve()
    info = get_repo_info(root, repo_id_override=config.repo_id)
    target_uri = resolve_ensure_db_uri(root, config, info.repo_id, db_uri=db_uri)
    meta = _index_meta(target_uri, config)

    if meta is None:
        report = build_index(
            root,
            config,
            db_uri=target_uri,
            embedder=embedder,
            full=True,
            optimize=False,
            repo_info=info,
        )
        staleness = check_staleness(root, report.meta)
        return EnsureResult(
            action="built_full",
            db_uri=target_uri,
            staleness=staleness,
            build=report,
        )

    staleness = check_staleness(root, meta)
    head_matches = staleness.local_head == meta.commit_sha
    if head_matches and staleness.dirty_status.is_dirty:
        return EnsureResult(
            action="dirty",
            db_uri=target_uri,
            staleness=staleness,
            build=None,
        )
    if head_matches:
        return EnsureResult(
            action="current",
            db_uri=target_uri,
            staleness=staleness,
            build=None,
        )

    report = build_index(
        root,
        config,
        db_uri=target_uri,
        embedder=embedder,
        full=False,
        optimize=False,
        repo_info=info,
    )
    action: EnsureAction = "built_full" if report.mode == "full" else "built_incremental"
    return EnsureResult(
        action=action,
        db_uri=target_uri,
        staleness=check_staleness(root, report.meta),
        build=report,
    )
