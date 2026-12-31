"""OpenAI-compatible `/v1/embeddings` HTTP provider with batching and exponential backoff."""

from __future__ import annotations

import os
import time

import httpx

from repoloop.embeddings.base import EmbedderError, EmbedderUnavailableError


class OpenAICompatEmbedder:
    """Embedding provider for OpenAI or any OpenAI-compatible `/embeddings` endpoint."""

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        *,
        dims: int = 1536,
        base_url: str = "https://api.openai.com/v1",
        api_key: str | None = None,
        batch_size: int = 64,
        timeout_secs: float = 30.0,
        max_retries: int = 4,
    ) -> None:
        self._model = model
        self._dims = dims
        self._base_url = base_url.rstrip("/")
        self._api_key = (
            api_key
            or os.environ.get("REPOLOOP_EMBEDDING_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or ""
        )
        self._batch_size = max(1, batch_size)
        self._timeout_secs = timeout_secs
        self._max_retries = max_retries

    @property
    def provider(self) -> str:
        return "openai_compat"

    @property
    def model_id(self) -> str:
        return self._model

    @property
    def dims(self) -> int:
        return self._dims

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _post_with_retry(
        self, client: httpx.Client, payload: dict[str, object]
    ) -> dict[str, object]:
        url = f"{self._base_url}/embeddings"
        last_exc: Exception | None = None
        for attempt in range(self._max_retries):
            try:
                resp = client.post(url, json=payload, headers=self._headers())
                resp.raise_for_status()
                return resp.json()
            except (httpx.ConnectError, httpx.TimeoutException) as exc:
                last_exc = exc
                if attempt + 1 < self._max_retries:
                    time.sleep(0.5 * (2**attempt))
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status in {429, 500, 502, 503, 504} and attempt + 1 < self._max_retries:
                    last_exc = exc
                    time.sleep(0.5 * (2**attempt))
                else:
                    raise EmbedderError(
                        f"Embeddings API HTTP {status}: {exc.response.text}"
                    ) from exc
        raise EmbedderUnavailableError(f"Embeddings endpoint unreachable at {url}: {last_exc}")

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        results: list[list[float]] = []
        with httpx.Client(timeout=self._timeout_secs) as client:
            for start in range(0, len(texts), self._batch_size):
                chunk = texts[start : start + self._batch_size]
                data = self._post_with_retry(client, {"model": self._model, "input": chunk})
                items = data.get("data")
                if not isinstance(items, list) or len(items) != len(chunk):
                    raise EmbedderError("Unexpected response shape from /embeddings")
                ordered = sorted(items, key=lambda item: item.get("index", 0))
                for item in ordered:
                    results.append([float(x) for x in item["embedding"]])
        if results and len(results[0]) != self._dims:
            self._dims = len(results[0])
        return results

    def embed_query(self, text: str) -> list[float]:
        return self.embed_batch([text])[0]
