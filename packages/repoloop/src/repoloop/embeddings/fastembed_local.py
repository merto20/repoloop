"""Local ONNX FastEmbed embedding provider (zero daemon required)."""

from __future__ import annotations

import logging
from typing import Any

from repoloop.embeddings.base import EmbedderUnavailableError

logger = logging.getLogger(__name__)


class FastEmbedLocalEmbedder:
    """Lazy-loading wrapper around fastembed.TextEmbedding."""

    def __init__(
        self,
        model_name: str = "BAAI/bge-small-en-v1.5",
        *,
        dims: int = 384,
        batch_size: int = 64,
    ) -> None:
        self._model_name = model_name
        self._dims = dims
        self._batch_size = batch_size
        self._model: Any = None

    @property
    def provider(self) -> str:
        return "fastembed"

    @property
    def model_id(self) -> str:
        return self._model_name

    @property
    def dims(self) -> int:
        return self._dims

    def _ensure_loaded(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            raise EmbedderUnavailableError(
                "fastembed is not installed. Install with `uv add 'repoloop[fastembed]'`."
            ) from exc
        try:
            logger.info("Loading FastEmbed model %s", self._model_name)
            self._model = TextEmbedding(model_name=self._model_name)
        except Exception as exc:
            raise EmbedderUnavailableError(
                f"Failed to load FastEmbed model '{self._model_name}': {exc}"
            ) from exc
        return self._model

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._ensure_loaded()
        vectors = [
            [float(x) for x in vec.tolist()]
            for vec in model.embed(texts, batch_size=self._batch_size)
        ]
        if vectors and len(vectors[0]) != self._dims:
            self._dims = len(vectors[0])
        return vectors

    def embed_query(self, text: str) -> list[float]:
        model = self._ensure_loaded()
        if hasattr(model, "query_embed"):
            vec = next(iter(model.query_embed([text])))
            return [float(x) for x in vec.tolist()]
        return self.embed_batch([text])[0]
