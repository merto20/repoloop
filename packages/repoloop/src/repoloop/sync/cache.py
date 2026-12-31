"""Local workstation snapshot cache (`~/.cache/repoloop`) with file locks, atomic swap, and LRU pruning."""

from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from filelock import FileLock

from repoloop.sync.manifest import SnapshotManifest
from repoloop.sync.tar_packager import extract_snapshot_archive

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CachedSnapshot:
    """Metadata for a locally cached extracted LanceDB snapshot."""

    repo_id: str
    commit_sha: str
    lance_dir: Path
    manifest: SnapshotManifest | None
    last_used_utc: str


class SnapshotCache:
    """Thread- and process-safe local SSD cache for Mode B snapshots."""

    def __init__(self, cache_root: Path, *, max_snapshots: int = 3) -> None:
        self._root = cache_root.expanduser().resolve()
        self._max_snapshots = max(1, max_snapshots)

    @property
    def root(self) -> Path:
        return self._root

    def _repo_dir(self, repo_id: str) -> Path:
        return self._root / repo_id

    def _lock_path(self, repo_id: str) -> Path:
        rdir = self._repo_dir(repo_id)
        rdir.mkdir(parents=True, exist_ok=True)
        return rdir / ".cache.lock"

    def _state_path(self, repo_id: str) -> Path:
        return self._repo_dir(repo_id) / "cache_state.json"

    def _read_state(self, repo_id: str) -> dict[str, object]:
        path = self._state_path(repo_id)
        if not path.is_file():
            return {"active_sha": None, "lru": {}}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {"active_sha": None, "lru": {}}

    def _write_state(self, repo_id: str, state: dict[str, object]) -> None:
        path = self._state_path(repo_id)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)

    def snapshot_dir(self, repo_id: str, commit_sha: str) -> Path:
        return self._repo_dir(repo_id) / f"{commit_sha}.lance"

    def has_snapshot(self, repo_id: str, commit_sha: str) -> bool:
        return self.snapshot_dir(repo_id, commit_sha).is_dir()

    def install_archive(
        self,
        archive_path: Path,
        manifest: SnapshotManifest,
        *,
        age_identity_file: str | None = None,
        force: bool = False,
    ) -> Path:
        """Verify, extract, atomically install `<sha>.lance/`, update active pointer, and LRU-prune."""
        repo_id = manifest.repo_id
        commit_sha = manifest.commit_sha

        with FileLock(str(self._lock_path(repo_id))):
            repo_dir = self._repo_dir(repo_id)
            repo_dir.mkdir(parents=True, exist_ok=True)
            final_dir = self.snapshot_dir(repo_id, commit_sha)

            if final_dir.is_dir() and not force:
                self._mark_active_locked(repo_id, commit_sha, manifest)
                return final_dir

            staging_dir = repo_dir / f".staging-{commit_sha}-{uuid.uuid4().hex[:8]}"
            backup_dir = repo_dir / f".backup-{commit_sha}-{uuid.uuid4().hex[:8]}"
            try:
                extract_snapshot_archive(
                    archive_path,
                    staging_dir,
                    expected_compressed_sha256=manifest.artifact.compressed_sha256,
                    expected_uncompressed_sha256=manifest.artifact.uncompressed_sha256,
                    encrypted=manifest.artifact.encrypted,
                    age_identity_file=age_identity_file,
                )

                # Atomic swap on same filesystem
                if final_dir.exists():
                    os.replace(final_dir, backup_dir)
                os.replace(staging_dir, final_dir)
                if backup_dir.exists():
                    shutil.rmtree(backup_dir, ignore_errors=True)
            except Exception:
                shutil.rmtree(staging_dir, ignore_errors=True)
                if backup_dir.exists() and not final_dir.exists():
                    os.replace(backup_dir, final_dir)
                raise

            manifest_file = repo_dir / f"{commit_sha}.manifest.json"
            tmp_manifest = manifest_file.with_suffix(".json.tmp")
            tmp_manifest.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
            os.replace(tmp_manifest, manifest_file)

            self._mark_active_locked(repo_id, commit_sha, manifest)
            self._prune_lru_locked(repo_id)
            return final_dir

    def _mark_active_locked(
        self,
        repo_id: str,
        commit_sha: str,
        manifest: SnapshotManifest | None = None,
    ) -> None:
        state = self._read_state(repo_id)
        lru = state.get("lru")
        if not isinstance(lru, dict):
            lru = {}
        lru[commit_sha] = datetime.now(UTC).isoformat()
        state["active_sha"] = commit_sha
        state["lru"] = lru
        if manifest is not None:
            state["active_manifest"] = manifest.model_dump(mode="json")
        self._write_state(repo_id, state)

    def _prune_lru_locked(self, repo_id: str) -> list[str]:
        state = self._read_state(repo_id)
        active_sha = state.get("active_sha")
        lru = state.get("lru")
        if not isinstance(lru, dict):
            return []

        repo_dir = self._repo_dir(repo_id)
        installed = {
            p.name[: -len(".lance")]
            for p in repo_dir.iterdir()
            if p.is_dir() and p.name.endswith(".lance")
        }
        # Order newest -> oldest by timestamp
        ordered = sorted(
            installed,
            key=lambda sha: str(lru.get(sha, "")),
            reverse=True,
        )
        keep: set[str] = set()
        if isinstance(active_sha, str) and active_sha in installed:
            keep.add(active_sha)
        for sha in ordered:
            if len(keep) >= self._max_snapshots:
                break
            keep.add(sha)

        removed: list[str] = []
        for sha in installed - keep:
            shutil.rmtree(self.snapshot_dir(repo_id, sha), ignore_errors=True)
            (repo_dir / f"{sha}.manifest.json").unlink(missing_ok=True)
            lru.pop(sha, None)
            removed.append(sha)

        if removed:
            state["lru"] = lru
            self._write_state(repo_id, state)
            logger.info("Pruned %d old cached snapshot(s) for %s", len(removed), repo_id)
        return removed

    def get_active_snapshot_dir(self, repo_id: str) -> Path | None:
        """Return active cached `<sha>.lance/` directory for `repo_id`, or None if empty."""
        repo_dir = self._repo_dir(repo_id)
        if not repo_dir.is_dir():
            return None
        with FileLock(str(self._lock_path(repo_id))):
            state = self._read_state(repo_id)
            active_sha = state.get("active_sha")
            if isinstance(active_sha, str):
                cand = self.snapshot_dir(repo_id, active_sha)
                if cand.is_dir():
                    return cand
            # Fallback to newest *.lance directory
            dirs = sorted(
                (p for p in repo_dir.iterdir() if p.is_dir() and p.name.endswith(".lance")),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            return dirs[0] if dirs else None

    def list_snapshots(self, repo_id: str) -> list[CachedSnapshot]:
        """List all cached snapshots for `repo_id`, newest first."""
        repo_dir = self._repo_dir(repo_id)
        if not repo_dir.is_dir():
            return []
        with FileLock(str(self._lock_path(repo_id))):
            state = self._read_state(repo_id)
            raw_lru = state.get("lru")
            lru: dict[str, object] = raw_lru if isinstance(raw_lru, dict) else {}
            items: list[CachedSnapshot] = []
            for p in repo_dir.iterdir():
                if not (p.is_dir() and p.name.endswith(".lance")):
                    continue
                sha = p.name[: -len(".lance")]
                manifest_path = repo_dir / f"{sha}.manifest.json"
                manifest = None
                if manifest_path.is_file():
                    try:
                        manifest = SnapshotManifest.model_validate_json(
                            manifest_path.read_text(encoding="utf-8")
                        )
                    except Exception:
                        manifest = None
                items.append(
                    CachedSnapshot(
                        repo_id=repo_id,
                        commit_sha=sha,
                        lance_dir=p,
                        manifest=manifest,
                        last_used_utc=str(lru.get(sha, "")),
                    )
                )
            items.sort(key=lambda s: s.last_used_utc, reverse=True)
            return items

    def clean(self, *, repo_id: str | None = None, all_repos: bool = False) -> int:
        """Delete cached snapshots for one repo or all repos. Returns number of removed dirs."""
        if not self._root.is_dir():
            return 0
        removed = 0
        if all_repos:
            for child in list(self._root.iterdir()):
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                    removed += 1
            return removed
        if repo_id:
            target = self._repo_dir(repo_id)
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
                removed += 1
        return removed
