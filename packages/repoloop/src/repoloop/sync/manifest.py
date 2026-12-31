"""Manifest (`latest.json`) and table-version pin models for Mode B snapshot sync."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

MANIFEST_VERSION = 1


class ArtifactInfo(BaseModel):
    """Integrity and packaging metadata for a `.lance.tar.zst[.age]` snapshot."""

    path: str
    encrypted: bool = False
    compressed_bytes: int
    uncompressed_bytes: int
    compressed_sha256: str
    uncompressed_sha256: str


class SnapshotManifest(BaseModel):
    """Pointer file (`latest.json`) written last after uploading a verified snapshot archive."""

    manifest_version: Literal[1] = MANIFEST_VERSION
    repo_id: str
    commit_sha: str
    branch: str
    built_at_utc: datetime
    schema_version: int
    chunker_version: str
    embedding_provider: str = "fastembed"
    embedding_model: str
    embedding_dims: int
    chunk_count: int
    table_versions: dict[str, int] = Field(default_factory=dict)
    artifact: ArtifactInfo
