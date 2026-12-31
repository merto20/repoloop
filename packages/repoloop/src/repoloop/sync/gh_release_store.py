"""GitHub Releases snapshot store adapter (Mode B)."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

import httpx

from repoloop.sync.base import SyncError
from repoloop.sync.manifest import SnapshotManifest


class GitHubReleaseSnapshotStore:
    """Mode B snapshot store storing `.lance.tar.zst[.age]` and `latest.json` as GitHub Release assets.

    URI format: `gh://owner/repo` or `github://owner/repo`.
    Uses a rolling release tag `<tag_prefix>-<repo_id>` to store snapshot assets.
    """

    def __init__(
        self,
        owner: str,
        repo: str,
        *,
        token: str | None = None,
        tag_prefix: str = "repoloop",
        api_base: str = "https://api.github.com",
        timeout_secs: float = 10.0,
    ) -> None:
        self._owner = owner
        self._repo = repo
        self._token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
        self._tag_prefix = tag_prefix
        self._api_base = api_base.rstrip("/")
        self._timeout_secs = timeout_secs

    @classmethod
    def from_uri(
        cls,
        uri: str,
        *,
        tag_prefix: str = "repoloop",
        timeout_secs: float = 10.0,
    ) -> GitHubReleaseSnapshotStore:
        parsed = urlparse(uri)
        if parsed.scheme not in {"gh", "github"} or not parsed.netloc:
            raise SyncError(f"Invalid GitHub release URI: {uri!r} (expected gh://owner/repo)")
        owner = parsed.netloc
        repo = parsed.path.strip("/")
        if not repo or "/" in repo:
            raise SyncError(f"Invalid GitHub release URI: {uri!r} (expected gh://owner/repo)")
        return cls(owner=owner, repo=repo, tag_prefix=tag_prefix, timeout_secs=timeout_secs)

    def _headers(self, accept: str = "application/vnd.github+json") -> dict[str, str]:
        headers = {
            "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _tag(self, repo_id: str) -> str:
        return f"{self._tag_prefix}-{repo_id}"

    def _get_release(self, client: httpx.Client, repo_id: str) -> dict[str, object] | None:
        tag = self._tag(repo_id)
        url = f"{self._api_base}/repos/{self._owner}/{self._repo}/releases/tags/{tag}"
        resp = client.get(url, headers=self._headers())
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()

    def _ensure_release(self, client: httpx.Client, repo_id: str) -> dict[str, object]:
        existing = self._get_release(client, repo_id)
        if existing is not None:
            return existing
        tag = self._tag(repo_id)
        url = f"{self._api_base}/repos/{self._owner}/{self._repo}/releases"
        resp = client.post(
            url,
            headers=self._headers(),
            json={
                "tag_name": tag,
                "name": f"repoloop snapshots ({repo_id})",
                "body": "Automated LanceDB snapshot archive storage for repoloop.",
                "draft": False,
                "prerelease": True,
            },
        )
        resp.raise_for_status()
        return resp.json()

    def _asset_name(self, artifact_rel_path: str) -> str:
        return Path(artifact_rel_path).name

    def _find_asset(self, release: dict[str, object], name: str) -> dict[str, object] | None:
        assets = release.get("assets")
        if not isinstance(assets, list):
            return None
        for asset in assets:
            if isinstance(asset, dict) and asset.get("name") == name:
                return asset
        return None

    def _upload_asset_bytes(
        self,
        client: httpx.Client,
        release: dict[str, object],
        asset_name: str,
        payload: bytes,
        content_type: str,
    ) -> None:
        existing = self._find_asset(release, asset_name)
        if existing is not None:
            del_url = existing.get("url")
            if isinstance(del_url, str):
                del_resp = client.delete(del_url, headers=self._headers())
                del_resp.raise_for_status()

        upload_url = str(release.get("upload_url", "")).split("{")[0]
        if not upload_url:
            raise SyncError("GitHub release missing upload_url")

        headers = self._headers()
        headers["Content-Type"] = content_type
        resp = client.post(
            upload_url,
            params={"name": asset_name},
            headers=headers,
            content=payload,
        )
        resp.raise_for_status()

    def read_manifest(self, repo_id: str) -> SnapshotManifest | None:
        try:
            with httpx.Client(timeout=self._timeout_secs, follow_redirects=True) as client:
                release = self._get_release(client, repo_id)
                if release is None:
                    return None
                asset = self._find_asset(release, "latest.json")
                asset_url = asset.get("url") if asset is not None else None
                if not isinstance(asset_url, str):
                    return None
                resp = client.get(asset_url, headers=self._headers("application/octet-stream"))
                resp.raise_for_status()
                return SnapshotManifest.model_validate_json(resp.text)
        except Exception as exc:
            raise SyncError(f"Failed to read GitHub Release manifest: {exc}") from exc

    def write_manifest(self, repo_id: str, manifest: SnapshotManifest) -> None:
        try:
            with httpx.Client(timeout=max(self._timeout_secs, 30.0)) as client:
                release = self._ensure_release(client, repo_id)
                self._upload_asset_bytes(
                    client,
                    release,
                    "latest.json",
                    manifest.model_dump_json(indent=2).encode("utf-8"),
                    "application/json",
                )
        except Exception as exc:
            raise SyncError(f"Failed to write GitHub Release manifest: {exc}") from exc

    def upload_artifact(self, repo_id: str, artifact_rel_path: str, local_file: Path) -> None:
        try:
            with httpx.Client(timeout=max(self._timeout_secs, 120.0)) as client:
                release = self._ensure_release(client, repo_id)
                self._upload_asset_bytes(
                    client,
                    release,
                    self._asset_name(artifact_rel_path),
                    local_file.read_bytes(),
                    "application/octet-stream",
                )
        except Exception as exc:
            raise SyncError(f"Failed to upload GitHub Release artifact: {exc}") from exc

    def download_artifact(self, repo_id: str, artifact_rel_path: str, dest_file: Path) -> Path:
        asset_name = self._asset_name(artifact_rel_path)
        try:
            with httpx.Client(
                timeout=max(self._timeout_secs, 120.0), follow_redirects=True
            ) as client:
                release = self._get_release(client, repo_id)
                if release is None:
                    raise SyncError(f"GitHub release tag '{self._tag(repo_id)}' not found")
                asset = self._find_asset(release, asset_name)
                asset_url = asset.get("url") if asset is not None else None
                if not isinstance(asset_url, str):
                    raise SyncError(
                        f"Asset '{asset_name}' not found on release '{self._tag(repo_id)}'"
                    )
                dest_file.parent.mkdir(parents=True, exist_ok=True)
                with client.stream(
                    "GET",
                    asset_url,
                    headers=self._headers("application/octet-stream"),
                ) as resp:
                    resp.raise_for_status()
                    with dest_file.open("wb") as out_fh:
                        for chunk in resp.iter_bytes():
                            out_fh.write(chunk)
                return dest_file
        except SyncError:
            raise
        except Exception as exc:
            raise SyncError(
                f"Failed to download GitHub Release artifact '{asset_name}': {exc}"
            ) from exc

    def list_artifacts(self, repo_id: str) -> list[str]:
        try:
            with httpx.Client(timeout=self._timeout_secs) as client:
                release = self._get_release(client, repo_id)
                if release is None:
                    return []
                assets = release.get("assets")
                if not isinstance(assets, list):
                    return []
                return sorted(
                    f"snapshots/{a['name']}"
                    for a in assets
                    if isinstance(a, dict) and ".lance.tar.zst" in str(a.get("name", ""))
                )
        except Exception as exc:
            raise SyncError(f"Failed to list GitHub Release assets: {exc}") from exc

    def delete_artifact(self, repo_id: str, artifact_rel_path: str) -> None:
        asset_name = self._asset_name(artifact_rel_path)
        try:
            with httpx.Client(timeout=self._timeout_secs) as client:
                release = self._get_release(client, repo_id)
                if release is None:
                    return
                asset = self._find_asset(release, asset_name)
                asset_url = asset.get("url") if asset is not None else None
                if isinstance(asset_url, str):
                    resp = client.delete(asset_url, headers=self._headers())
                    resp.raise_for_status()
        except Exception as exc:
            raise SyncError(f"Failed to delete GitHub Release asset '{asset_name}': {exc}") from exc
