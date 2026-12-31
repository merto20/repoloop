"""S3 / Cloudflare R2 / MinIO archive store (Mode B) and direct LanceDB URI helper (Mode A)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from repoloop.sync.base import SyncError
from repoloop.sync.manifest import SnapshotManifest


def parse_s3_uri(uri: str) -> tuple[str, str]:
    """Parse `s3://bucket/optional/prefix` into `(bucket, prefix)`."""
    parsed = urlparse(uri)
    if parsed.scheme != "s3" or not parsed.netloc:
        raise SyncError(f"Invalid S3 URI: {uri!r}")
    bucket = parsed.netloc
    prefix = parsed.path.strip("/")
    return bucket, prefix


def build_direct_s3_uri(bucket: str, prefix: str, repo_id: str) -> str:
    """Construct canonical Mode A live LanceDB URI (`s3://bucket/<prefix>/<repo_id>/db/`)."""
    parts = [p.strip("/") for p in (prefix, repo_id, "db") if p and p.strip("/")]
    return f"s3://{bucket}/{'/'.join(parts)}/"


class S3SnapshotStore:
    """Mode B snapshot archive store backed by AWS S3, Cloudflare R2, or MinIO."""

    def __init__(
        self,
        bucket: str,
        *,
        prefix: str = "",
        endpoint_url: str | None = None,
        region_name: str | None = None,
        timeout_secs: float = 10.0,
        client: Any = None,
    ) -> None:
        self._bucket = bucket
        self._prefix = prefix.strip("/")
        self._endpoint_url = endpoint_url or os.environ.get("AWS_ENDPOINT_URL")
        self._region_name = (
            region_name or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        )
        self._timeout_secs = timeout_secs
        self._client = client

    @classmethod
    def from_uri(
        cls,
        uri: str,
        *,
        endpoint_url: str | None = None,
        region_name: str | None = None,
        timeout_secs: float = 10.0,
    ) -> S3SnapshotStore:
        bucket, prefix = parse_s3_uri(uri)
        return cls(
            bucket=bucket,
            prefix=prefix,
            endpoint_url=endpoint_url,
            region_name=region_name,
            timeout_secs=timeout_secs,
        )

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:
            raise SyncError(
                "boto3 is required for S3 sync. Install with `uv add 'repoloop[s3]'`."
            ) from exc

        cfg = Config(
            connect_timeout=self._timeout_secs,
            read_timeout=max(self._timeout_secs, 30.0),
            retries={"max_attempts": 3, "mode": "standard"},
        )
        self._client = boto3.client(
            "s3",
            endpoint_url=self._endpoint_url,
            region_name=self._region_name,
            config=cfg,
        )
        return self._client

    def _key(self, repo_id: str, rel_path: str) -> str:
        parts = [p for p in (self._prefix, repo_id, rel_path.lstrip("/")) if p]
        return "/".join(parts)

    def read_manifest(self, repo_id: str) -> SnapshotManifest | None:
        client = self._get_client()
        key = self._key(repo_id, "latest.json")
        try:
            resp = client.get_object(Bucket=self._bucket, Key=key)
            body = resp["Body"].read().decode("utf-8")
            return SnapshotManifest.model_validate_json(body)
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            if code in {"NoSuchKey", "404", "NotFound"}:
                return None
            raise SyncError(f"Failed to read s3://{self._bucket}/{key}: {exc}") from exc

    def write_manifest(self, repo_id: str, manifest: SnapshotManifest) -> None:
        client = self._get_client()
        key = self._key(repo_id, "latest.json")
        try:
            client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=manifest.model_dump_json(indent=2).encode("utf-8"),
                ContentType="application/json",
            )
        except Exception as exc:
            raise SyncError(f"Failed to write s3://{self._bucket}/{key}: {exc}") from exc

    def upload_artifact(self, repo_id: str, artifact_rel_path: str, local_file: Path) -> None:
        client = self._get_client()
        key = self._key(repo_id, artifact_rel_path)
        try:
            client.upload_file(str(local_file), self._bucket, key)
        except Exception as exc:
            raise SyncError(
                f"Failed to upload artifact to s3://{self._bucket}/{key}: {exc}"
            ) from exc

    def download_artifact(self, repo_id: str, artifact_rel_path: str, dest_file: Path) -> Path:
        client = self._get_client()
        key = self._key(repo_id, artifact_rel_path)
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            client.download_file(self._bucket, key, str(dest_file))
            return dest_file
        except Exception as exc:
            raise SyncError(f"Failed to download s3://{self._bucket}/{key}: {exc}") from exc

    def list_artifacts(self, repo_id: str) -> list[str]:
        client = self._get_client()
        prefix = self._key(repo_id, "snapshots/")
        try:
            paginator = client.get_paginator("list_objects_v2")
            found: list[str] = []
            repo_prefix = self._key(repo_id, "") + "/"
            for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    if ".lance.tar.zst" in key:
                        rel = key[len(repo_prefix) :] if key.startswith(repo_prefix) else key
                        found.append(rel)
            return sorted(found)
        except Exception as exc:
            raise SyncError(
                f"Failed to list artifacts under s3://{self._bucket}/{prefix}: {exc}"
            ) from exc

    def delete_artifact(self, repo_id: str, artifact_rel_path: str) -> None:
        client = self._get_client()
        key = self._key(repo_id, artifact_rel_path)
        try:
            client.delete_object(Bucket=self._bucket, Key=key)
        except Exception as exc:
            raise SyncError(f"Failed to delete s3://{self._bucket}/{key}: {exc}") from exc
