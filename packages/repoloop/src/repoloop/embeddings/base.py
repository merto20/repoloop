"""Pluggable Embedder protocol, deterministic hash embedder, and provider factory."""

from __future__ import annotations

import hashlib
import math
import re
import struct
from typing import Protocol, runtime_checkable

from repoloop.config import EmbeddingsConfig


class EmbedderError(RuntimeError):
    """Base error for embedding failures."""


class EmbedderUnavailableError(EmbedderError):
    """Raised when an embedding provider is disabled or unreachable."""


@runtime_checkable
class Embedder(Protocol):
    """Interface implemented by all embedding providers."""

    @property
    def provider(self) -> str: ...

    @property
    def model_id(self) -> str: ...

    @property
    def dims(self) -> int: ...

    def embed_batch(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class HashEmbedder:
    """Deterministic local feature-hashing embedder (zero external downloads; ideal for offline/CI)."""

    _TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")

    def __init__(self, dims: int = 384, model_id: str = "hash-v1") -> None:
        self._dims = dims
        self._model_id = model_id

    @property
    def provider(self) -> str:
        return "hash"

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dims(self) -> int:
        return self._dims

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self._dims
        tokens = self._TOKEN_RE.findall(text.lower())
        if not tokens:
            vec[0] = 1.0
            return vec

        # Split camelCase/snake_case subtokens for better code recall
        expanded: list[str] = []
        for tok in tokens:
            expanded.append(tok)
            if "_" in tok:
                expanded.extend(part for part in tok.split("_") if part)

        for tok in expanded:
            digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
            idx, sign_bits = struct.unpack("<II", digest)
            bucket = idx % self._dims
            sign = 1.0 if (sign_bits & 1) == 0 else -1.0
            vec[bucket] += sign

        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed_one(text)


def create_embedder(config: EmbeddingsConfig) -> Embedder:
    """Instantiate the configured embedding provider."""
    if config.provider == "none":
        raise EmbedderUnavailableError("Embedding provider is set to 'none' (FTS-only mode).")
    if config.provider == "hash":
        return HashEmbedder(dims=config.dims, model_id=config.model or "hash-v1")
    if config.provider == "fastembed":
        from repoloop.embeddings.fastembed_local import FastEmbedLocalEmbedder

        return FastEmbedLocalEmbedder(
            model_name=config.model,
            dims=config.dims,
            batch_size=config.batch_size,
        )
    if config.provider == "ollama":
        from repoloop.embeddings.ollama import OllamaEmbedder

        return OllamaEmbedder(
            model=config.model,
            dims=config.dims,
            base_url=config.base_url or "http://localhost:11434",
            batch_size=config.batch_size,
            timeout_secs=config.timeout_secs,
        )
    if config.provider == "openai_compat":
        from repoloop.embeddings.openai_compat import OpenAICompatEmbedder

        return OpenAICompatEmbedder(
            model=config.model,
            dims=config.dims,
            base_url=config.base_url or "https://api.openai.com/v1",
            api_key=config.api_key,
            batch_size=config.batch_size,
            timeout_secs=config.timeout_secs,
        )
    raise EmbedderError(f"Unsupported embedding provider: {config.provider}")
