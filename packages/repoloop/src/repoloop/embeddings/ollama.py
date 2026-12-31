"""Ollama local HTTP embedding provider with batching and exponential backoff."""

from __future__ import annotations

import time

import httpx

from repoloop.embeddings.base import EmbedderError, EmbedderUnavailableError


class OllamaEmbedder:
    """Embedding provider backed by an Ollama server (`/api/embed`)."""

    def __init__(
        self,
        model: str = "nomic-embed-text",
        *,
        dims: int = 768,
        base_url: str = "http://localhost:11434",
        batch_size: int = 32,
        timeout_secs: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        self._model = model
        self._dims = dims
        self._base_url = base_url.rstrip("/")
        self._batch_size = max(1, batch_size)
        self._timeout_secs = timeout_secs
        self._max_retries = max_retries

    @property
    def provider(self) -> str:
        return "ollama"

    @property
    def model_id(self) -> str:
        return self._model

    @property
    def dims(self) -> int:
        return self._dims

    def _post_with_retry(
        self, client: httpx.Client, url: str, payload: dict[str, object]
    ) -> dict[str, object]:
        last_exc: Exception | None = None
        for attempt in range(self._max_retries):
            try:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                return resp.json()
            except (httpx.ConnectError, httpx.TimeoutException) as exc:
                last_exc = exc
                if attempt + 1 < self._max_retries:
                    time.sleep(0.5 * (2**attempt))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code >= 500 and attempt + 1 < self._max_retries:
                    last_exc = exc
                    time.sleep(0.5 * (2**attempt))
                else:
                    raise EmbedderError(
                        f"Ollama HTTP error {exc.response.status_code}: {exc.response.text}"
                    ) from exc
        raise EmbedderUnavailableError(f"Ollama unreachable at {self._base_url}: {last_exc}")

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        results: list[list[float]] = []
        with httpx.Client(timeout=self._timeout_secs) as client:
            for start in range(0, len(texts), self._batch_size):
                chunk = texts[start : start + self._batch_size]
                data = self._post_with_retry(
                    client,
                    f"{self._base_url}/api/embed",
                    {"model": self._model, "input": chunk},
                )
                embeddings = data.get("embeddings")
                if not isinstance(embeddings, list) or len(embeddings) != len(chunk):
                    raise EmbedderError("Unexpected response shape from Ollama /api/embed")
                for vec in embeddings:
                    results.append([float(x) for x in vec])
        if results and len(results[0]) != self._dims:
            self._dims = len(results[0])
        return results

    def embed_query(self, text: str) -> list[float]:
        return self.embed_batch([text])[0]
