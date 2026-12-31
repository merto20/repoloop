"""Configuration management for repoloop (CLI > env > .repoloop.toml > user config)."""

from __future__ import annotations

import logging
import os
import sys
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

DEFAULT_USER_CONFIG_PATH = Path.home() / ".config" / "repoloop" / "config.toml"
REPO_CONFIG_FILENAME = ".repoloop.toml"


def configure_logging(level: str = "INFO") -> None:
    """Configure root/repoloop logging strictly to stderr so MCP stdout stays clean."""
    numeric = getattr(logging, level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    root = logging.getLogger("repoloop")
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(numeric)
    root.propagate = False


class StorageConfig(BaseModel):
    """Storage backend settings for Mode A (direct) and Mode B (snapshot)."""

    uri: str = ""
    adapter: Literal["auto", "fs", "s3", "gh_release", "direct"] = "auto"
    aws_endpoint_url: str | None = None
    aws_region: str | None = None
    storage_options: dict[str, str] = Field(default_factory=dict)
    read_consistency_interval_secs: int = 30
    gh_release_tag_prefix: str = "repoloop"

    def resolved_storage_options(self) -> dict[str, str]:
        """Build storage_options dict suitable for lancedb.connect()."""
        opts = dict(self.storage_options)
        endpoint = self.aws_endpoint_url or os.environ.get("AWS_ENDPOINT_URL")
        if endpoint and "aws_endpoint" not in opts:
            opts["aws_endpoint"] = endpoint
            if endpoint.startswith("http://"):
                opts.setdefault("allow_http", "true")
        region = (
            self.aws_region or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        )
        if region and "aws_region" not in opts:
            opts["aws_region"] = region
        return opts


class EncryptionConfig(BaseModel):
    """Optional age encryption settings for Mode B snapshot archives."""

    enabled: bool = False
    age_recipients: list[str] = Field(default_factory=list)
    age_identity_file: str | None = None


class EmbeddingsConfig(BaseModel):
    """Pluggable embedding provider configuration."""

    provider: Literal["fastembed", "ollama", "openai_compat", "hash", "none"] = "fastembed"
    model: str = "BAAI/bge-small-en-v1.5"
    dims: int = 384
    batch_size: int = 64
    base_url: str | None = None
    api_key: str | None = None
    timeout_secs: float = 30.0


class DiscoveryConfig(BaseModel):
    """File discovery, denylist, and size limits."""

    include_untracked: bool = False
    max_file_bytes: int = 512 * 1024
    extra_excludes: list[str] = Field(default_factory=list)


class ChunkingConfig(BaseModel):
    """AST-aware chunking parameters."""

    max_chunk_tokens: int = 500
    overlap_lines: int = 15


class MCPConfig(BaseModel):
    """Response budgets for MCP tool text, independent of indexing and CLI output."""

    default_max_tokens: int = Field(default=500, gt=0)
    hard_max_tokens: int = Field(default=2000, gt=0)
    default_detail: Literal["minimal", "signature", "full"] = "minimal"
    tokenizer: Literal["auto", "cl100k_base", "o200k_base"] = "auto"
    telemetry: bool = False
    input_usd_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    session_ttl_secs: float = Field(default=3600, gt=0)


class IndexingConfig(BaseModel):
    """LanceDB adaptive ANN and compaction parameters."""

    ann_flat_threshold: int = 5_000
    ann_pq_threshold: int = 100_000
    cleanup_older_than_days: int = 7


class CacheConfig(BaseModel):
    """Local workstation cache settings for Mode B snapshots."""

    dir: Path = Field(default_factory=lambda: Path.home() / ".cache" / "repoloop")
    max_snapshots: int = 3
    sync_timeout_secs: float = 3.0


class RepoLoopConfig(BaseModel):
    """Top-level repoloop settings."""

    repo_id: str | None = None
    mode: Literal["direct", "snapshot"] = "snapshot"
    local_db_path: Path | None = None
    log_level: str = "INFO"
    storage: StorageConfig = Field(default_factory=StorageConfig)
    encryption: EncryptionConfig = Field(default_factory=EncryptionConfig)
    embeddings: EmbeddingsConfig = Field(default_factory=EmbeddingsConfig)
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)
    chunking: ChunkingConfig = Field(default_factory=ChunkingConfig)
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    indexing: IndexingConfig = Field(default_factory=IndexingConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    memory_file: str | None = None

    def effective_local_db_path(self, repo_root: Path, resolved_repo_id: str) -> Path:
        """Return local staging/working LanceDB directory."""
        if self.local_db_path is not None:
            return self.local_db_path.expanduser()
        return repo_root / ".repoloop" / f"{resolved_repo_id}.lance"


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        elif val is not None:
            merged[key] = val
    return merged


def _load_toml_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    if not isinstance(data, dict):
        return {}
    return data


def _parse_bool(raw: str) -> bool:
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_overrides(env: dict[str, str] | None = None) -> dict[str, Any]:
    """Read REPOLOOP_* environment variables into nested config dictionary."""
    source = os.environ if env is None else env
    out: dict[str, Any] = {}

    def _set(path: tuple[str, ...], value: Any) -> None:
        cur = out
        for part in path[:-1]:
            cur = cur.setdefault(part, {})
        cur[path[-1]] = value

    simple_map: dict[str, tuple[tuple[str, ...], Any]] = {
        "REPOLOOP_REPO_ID": (("repo_id",), str),
        "REPOLOOP_MODE": (("mode",), str),
        "REPOLOOP_LOCAL_DB_PATH": (("local_db_path",), Path),
        "REPOLOOP_LOG_LEVEL": (("log_level",), str),
        "REPOLOOP_MEMORY_FILE": (("memory_file",), str),
        "REPOLOOP_STORAGE_URI": (("storage", "uri"), str),
        "REPOLOOP_STORAGE_ADAPTER": (("storage", "adapter"), str),
        "REPOLOOP_AWS_ENDPOINT_URL": (("storage", "aws_endpoint_url"), str),
        "REPOLOOP_AWS_REGION": (("storage", "aws_region"), str),
        "REPOLOOP_READ_CONSISTENCY_SECS": (("storage", "read_consistency_interval_secs"), int),
        "REPOLOOP_ENCRYPTION_ENABLED": (("encryption", "enabled"), _parse_bool),
        "REPOLOOP_AGE_IDENTITY_FILE": (("encryption", "age_identity_file"), str),
        "REPOLOOP_EMBEDDING_PROVIDER": (("embeddings", "provider"), str),
        "REPOLOOP_EMBEDDING_MODEL": (("embeddings", "model"), str),
        "REPOLOOP_EMBEDDING_DIMS": (("embeddings", "dims"), int),
        "REPOLOOP_EMBEDDING_BATCH_SIZE": (("embeddings", "batch_size"), int),
        "REPOLOOP_EMBEDDING_BASE_URL": (("embeddings", "base_url"), str),
        "REPOLOOP_EMBEDDING_API_KEY": (("embeddings", "api_key"), str),
        "REPOLOOP_INCLUDE_UNTRACKED": (("discovery", "include_untracked"), _parse_bool),
        "REPOLOOP_MAX_FILE_BYTES": (("discovery", "max_file_bytes"), int),
        "REPOLOOP_MAX_CHUNK_TOKENS": (("chunking", "max_chunk_tokens"), int),
        "REPOLOOP_OVERLAP_LINES": (("chunking", "overlap_lines"), int),
        "REPOLOOP_MCP_DEFAULT_MAX_TOKENS": (("mcp", "default_max_tokens"), int),
        "REPOLOOP_MCP_HARD_MAX_TOKENS": (("mcp", "hard_max_tokens"), int),
        "REPOLOOP_MCP_DEFAULT_DETAIL": (("mcp", "default_detail"), str),
        "REPOLOOP_MCP_TOKENIZER": (("mcp", "tokenizer"), str),
        "REPOLOOP_MCP_TELEMETRY": (("mcp", "telemetry"), _parse_bool),
        "REPOLOOP_MCP_INPUT_USD_PER_MILLION": (("mcp", "input_usd_per_million"), float),
        "REPOLOOP_MCP_SESSION_TTL_SECS": (("mcp", "session_ttl_secs"), float),
        "REPOLOOP_CACHE_DIR": (("cache", "dir"), Path),
        "REPOLOOP_CACHE_MAX_SNAPSHOTS": (("cache", "max_snapshots"), int),
        "REPOLOOP_SYNC_TIMEOUT_SECS": (("cache", "sync_timeout_secs"), float),
    }

    for env_key, (target_path, converter) in simple_map.items():
        raw = source.get(env_key)
        if raw is not None and raw != "":
            _set(target_path, converter(raw))

    if raw_recipients := source.get("REPOLOOP_AGE_RECIPIENTS"):
        recipients = [r.strip() for r in raw_recipients.split(",") if r.strip()]
        if recipients:
            _set(("encryption", "age_recipients"), recipients)

    if raw_excludes := source.get("REPOLOOP_EXTRA_EXCLUDES"):
        excludes = [e.strip() for e in raw_excludes.split(",") if e.strip()]
        if excludes:
            _set(("discovery", "extra_excludes"), excludes)

    for key, val in source.items():
        if key.startswith("REPOLOOP_STORAGE_OPT_"):
            opt_name = key[len("REPOLOOP_STORAGE_OPT_") :].lower()
            _set(("storage", "storage_options", opt_name), val)

    return out


def load_config(
    repo_root: Path | None = None,
    *,
    config_file: Path | None = None,
    user_config_file: Path | None = None,
    cli_overrides: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
) -> RepoLoopConfig:
    """Load config with precedence: CLI > REPOLOOP_* env > .repoloop.toml > user config."""
    merged: dict[str, Any] = {}

    user_path = user_config_file or DEFAULT_USER_CONFIG_PATH
    merged = _deep_merge(merged, _load_toml_file(user_path))

    if repo_root is not None:
        merged = _deep_merge(merged, _load_toml_file(repo_root / REPO_CONFIG_FILENAME))

    if config_file is not None:
        merged = _deep_merge(merged, _load_toml_file(config_file))

    merged = _deep_merge(merged, _env_overrides(env))

    if cli_overrides:
        merged = _deep_merge(merged, cli_overrides)

    return RepoLoopConfig.model_validate(merged)
