"""Filesystem / NAS / SMB / Dropbox snapshot store adapter (Mode B)."""

from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

from repoloop.sync.base import SyncError
from repoloop.sync.manifest import SnapshotManifest


class FilesystemSnapshotStore:
    """Mode B store backed by a local, NAS, SMB, or synced cloud folder.

    Never opens a live LanceDB directory on the shared mount; only reads/writes
    immutable `.lance.tar.zst[.age]` archives and atomic `latest.json` manifests.
    """

    def __init__(self, root_dir: Path) -> None:
        self._root = root_dir.expanduser().resolve()

    @property
    def root(self) -> Path:
        return self._root

    def _repo_dir(self, repo_id: str) -> Path:
        return self._root / repo_id

    def _manifest_path(self, repo_id: str) -> Path:
        return self._repo_dir(repo_id) / "latest.json"

    def _artifact_path(self, repo_id: str, artifact_rel_path: str) -> Path:
        rel = artifact_rel_path.lstrip("/")
        target = (self._repo_dir(repo_id) / rel).resolve()
        repo_root = self._repo_dir(repo_id).resolve()
        try:
            target.relative_to(repo_root)
        except ValueError as exc:
            raise SyncError(
                f"Unsafe artifact path escaping store root: {artifact_rel_path!r}"
            ) from exc
        return target

    def read_manifest(self, repo_id: str) -> SnapshotManifest | None:
        path = self._manifest_path(repo_id)
        if not path.is_file():
            return None
        try:
            return SnapshotManifest.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise SyncError(f"Failed to parse manifest {path}: {exc}") from exc

    def write_manifest(self, repo_id: str, manifest: SnapshotManifest) -> None:
        path = self._manifest_path(repo_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / f".latest-{uuid.uuid4().hex[:8]}.json.tmp"
        tmp.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def upload_artifact(self, repo_id: str, artifact_rel_path: str, local_file: Path) -> None:
        dest = self._artifact_path(repo_id, artifact_rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.parent / f".{dest.name}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            shutil.copy2(local_file, tmp)
            os.replace(tmp, dest)
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            raise SyncError(f"Failed to write artifact to {dest}: {exc}") from exc

    def download_artifact(self, repo_id: str, artifact_rel_path: str, dest_file: Path) -> Path:
        src = self._artifact_path(repo_id, artifact_rel_path)
        if not src.is_file():
            raise SyncError(f"Snapshot artifact not found: {src}")
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest_file)
        return dest_file

    def list_artifacts(self, repo_id: str) -> list[str]:
        snaps_dir = self._repo_dir(repo_id) / "snapshots"
        if not snaps_dir.is_dir():
            return []
        return sorted(
            f"snapshots/{p.name}"
            for p in snaps_dir.iterdir()
            if p.is_file() and ".lance.tar.zst" in p.name
        )

    def delete_artifact(self, repo_id: str, artifact_rel_path: str) -> None:
        target = self._artifact_path(repo_id, artifact_rel_path)
        target.unlink(missing_ok=True)
