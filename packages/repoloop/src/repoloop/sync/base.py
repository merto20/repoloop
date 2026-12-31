"""Dual-mode sync protocols, store factory, and Mode A / Mode B push & pull orchestration."""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from repoloop.config import RepoLoopConfig
from repoloop.storage.builder import connect_lancedb
from repoloop.storage.maintenance import optimize_database
from repoloop.storage.schemas import CHUNKS_TABLE, get_latest_meta
from repoloop.sync.cache import SnapshotCache
from repoloop.sync.manifest import ArtifactInfo, SnapshotManifest
from repoloop.sync.tar_packager import package_lance_dir

logger = logging.getLogger(__name__)


class SyncError(RuntimeError):
    """Raised when remote snapshot upload, download, or connection fails."""


@runtime_checkable
class SnapshotStore(Protocol):
    """Mode B remote archive store interface (FS/NAS, S3 archive, GitHub Releases)."""

    def read_manifest(self, repo_id: str) -> SnapshotManifest | None: ...

    def write_manifest(self, repo_id: str, manifest: SnapshotManifest) -> None: ...

    def upload_artifact(self, repo_id: str, artifact_rel_path: str, local_file: Path) -> None: ...

    def download_artifact(self, repo_id: str, artifact_rel_path: str, dest_file: Path) -> Path: ...

    def list_artifacts(self, repo_id: str) -> list[str]: ...

    def delete_artifact(self, repo_id: str, artifact_rel_path: str) -> None: ...


@dataclass(frozen=True)
class PushResult:
    """Outcome of packaging and pushing a Mode B snapshot."""

    manifest: SnapshotManifest
    artifact_rel_path: str


@dataclass(frozen=True)
class PullResult:
    """Outcome of checking remote `latest.json` and ensuring local SSD cache is up to date."""

    manifest: SnapshotManifest | None
    local_lance_dir: Path | None
    downloaded: bool
    message: str


def connect_direct_remote(config: RepoLoopConfig) -> Any:
    """Mode A: open live LanceDB connection over s3://, gs://, az://, or direct URI."""
    if not config.storage.uri:
        raise SyncError(
            "Mode A (direct) requires `storage.uri` (e.g. s3://bucket/repoloop/<repo>/db/)."
        )
    return connect_lancedb(
        config.storage.uri,
        storage_options=config.storage.resolved_storage_options(),
        read_consistency_interval=timedelta(seconds=config.storage.read_consistency_interval_secs),
    )


def create_snapshot_store(config: RepoLoopConfig) -> SnapshotStore:
    """Resolve and instantiate the configured Mode B SnapshotStore adapter."""
    uri = config.storage.uri.strip()
    adapter = config.storage.adapter

    if adapter == "auto":
        if uri.startswith("s3://"):
            adapter = "s3"
        elif uri.startswith("gh://") or uri.startswith("github://"):
            adapter = "gh_release"
        elif uri:
            adapter = "fs"
        else:
            raise SyncError(
                "No storage URI configured. Set `storage.uri` in `.repoloop.toml` or `REPOLOOP_STORAGE_URI`."
            )

    if adapter == "fs":
        from repoloop.sync.fs_store import FilesystemSnapshotStore

        return FilesystemSnapshotStore(Path(uri).expanduser())

    if adapter == "s3":
        from repoloop.sync.s3_store import S3SnapshotStore

        return S3SnapshotStore.from_uri(
            uri,
            endpoint_url=config.storage.aws_endpoint_url,
            region_name=config.storage.aws_region,
            timeout_secs=config.cache.sync_timeout_secs,
        )

    if adapter == "gh_release":
        from repoloop.sync.gh_release_store import GitHubReleaseSnapshotStore

        return GitHubReleaseSnapshotStore.from_uri(
            uri,
            tag_prefix=config.storage.gh_release_tag_prefix,
            timeout_secs=config.cache.sync_timeout_secs,
        )

    raise SyncError(f"Unsupported snapshot store adapter: {adapter}")


def push_snapshot(
    local_lance_dir: Path,
    config: RepoLoopConfig,
    *,
    store: SnapshotStore | None = None,
    compact_before_pack: bool = True,
) -> PushResult:
    """Compact local LanceDB dir, package `.lance.tar.zst[.age]`, upload, and flip `latest.json` last."""
    db = connect_lancedb(local_lance_dir)
    if compact_before_pack:
        optimize_database(db, cleanup_older_than=timedelta(0), delete_unverified=True)

    meta = get_latest_meta(db)
    if meta is None:
        raise SyncError(f"No meta snapshot found in {local_lance_dir}; run `repoloop build` first.")

    chunks_tbl = db.open_table(CHUNKS_TABLE)
    chunk_count = int(chunks_tbl.count_rows())

    active_store = store or create_snapshot_store(config)
    suffix = ".lance.tar.zst.age" if config.encryption.enabled else ".lance.tar.zst"
    artifact_rel_path = f"snapshots/{meta.commit_sha}{suffix}"

    with tempfile.TemporaryDirectory(prefix="repoloop-pack-") as tmp:
        archive_file = Path(tmp) / f"{meta.commit_sha}{suffix}"
        packaged = package_lance_dir(
            local_lance_dir,
            archive_file,
            encrypt=config.encryption.enabled,
            age_recipients=config.encryption.age_recipients,
        )

        # Upload artifact FIRST before flipping latest.json
        active_store.upload_artifact(meta.repo_id, artifact_rel_path, archive_file)

    manifest = SnapshotManifest(
        repo_id=meta.repo_id,
        commit_sha=meta.commit_sha,
        branch=meta.branch,
        built_at_utc=meta.built_at_utc,
        schema_version=meta.schema_version,
        chunker_version=meta.chunker_version,
        embedding_provider=meta.embedding_provider,
        embedding_model=meta.embedding_model,
        embedding_dims=meta.embedding_dims,
        chunk_count=chunk_count,
        table_versions=meta.table_versions(),
        artifact=ArtifactInfo(
            path=artifact_rel_path,
            encrypted=packaged.encrypted,
            compressed_bytes=packaged.compressed_bytes,
            uncompressed_bytes=packaged.uncompressed_bytes,
            compressed_sha256=packaged.compressed_sha256,
            uncompressed_sha256=packaged.uncompressed_sha256,
        ),
    )

    # Atomic manifest flip LAST
    active_store.write_manifest(meta.repo_id, manifest)
    return PushResult(manifest=manifest, artifact_rel_path=artifact_rel_path)


def pull_snapshot(
    repo_id: str,
    config: RepoLoopConfig,
    *,
    store: SnapshotStore | None = None,
    cache: SnapshotCache | None = None,
    force: bool = False,
) -> PullResult:
    """Check remote `latest.json`, download newer snapshot if needed, and extract into local SSD cache."""
    active_cache = cache or SnapshotCache(
        config.cache.dir,
        max_snapshots=config.cache.max_snapshots,
    )
    active_store = store or create_snapshot_store(config)

    manifest = active_store.read_manifest(repo_id)
    if manifest is None:
        cached = active_cache.get_active_snapshot_dir(repo_id)
        return PullResult(
            manifest=None,
            local_lance_dir=cached,
            downloaded=False,
            message=f"No remote latest.json found for '{repo_id}'.",
        )

    if not force and active_cache.has_snapshot(repo_id, manifest.commit_sha):
        local_dir = active_cache.snapshot_dir(repo_id, manifest.commit_sha)
        return PullResult(
            manifest=manifest,
            local_lance_dir=local_dir,
            downloaded=False,
            message=f"Cache already has snapshot {manifest.commit_sha[:12]}.",
        )

    with tempfile.TemporaryDirectory(prefix="repoloop-pull-") as tmp:
        archive_dest = Path(tmp) / Path(manifest.artifact.path).name
        active_store.download_artifact(repo_id, manifest.artifact.path, archive_dest)
        local_dir = active_cache.install_archive(
            archive_dest,
            manifest,
            age_identity_file=config.encryption.age_identity_file,
            force=force,
        )

    return PullResult(
        manifest=manifest,
        local_lance_dir=local_dir,
        downloaded=True,
        message=f"Pulled and verified snapshot {manifest.commit_sha[:12]} into {local_dir}.",
    )
