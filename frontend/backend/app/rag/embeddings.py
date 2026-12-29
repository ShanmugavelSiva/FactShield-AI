"""Text embeddings from a replaceable provider outside the API process."""

from __future__ import annotations

import math
import os
import time
from typing import Protocol
from urllib.parse import urlsplit

import requests

BATCH = 16
PATHS = {"ollama": "/api/embed", "openai": "/v1/embeddings"}
_LOCAL = {"127.0.0.1", "::1", "localhost"}
# Qwen3 embeddings are trained to receive the search task together with the query.
QUERY_PROMPT = "Instruct: Given a claim, retrieve news passages that support or refute it\nQuery: "


class ProviderUnavailable(Exception):
    """The embedding model or the vector index cannot be used right now."""


class Embedder(Protocol):
    # Vectors from different models must never be compared, so this names the index.
    model: str

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class OllamaEmbedder:
    """An embedding server: Ollama on this computer, or a remote one that speaks one of two interfaces.

    "ollama" is POST /api/embed, "openai" is POST /v1/embeddings as many hosts offer it. The model stays the same
    unless the operator names another one, and each model has its own index.
    """

    def __init__(
        self, url: str = "http://127.0.0.1:11434", model: str = "qwen3-embedding:0.6b", timeout: float = 60, token: str = "",
        api: str = "ollama", dimensions: int | None = None, retry_delay: float = 0.5,
    ):
        if api not in PATHS:
            raise ValueError("FACTSHIELD_EMBEDDING_API must be ollama or openai")
        self._url, self.model, self._timeout = url.rstrip("/") + PATHS[api], model, timeout
        self._api, self._dimensions, self._retry_delay = api, dimensions, retry_delay
        # For a server on another computer, behind a proxy that checks the token.
        self._options = {"headers": {"Authorization": f"Bearer {token}"}} if token else {}
        self._unsafe = bool(token) and urlsplit(url).scheme != "https" and urlsplit(url).hostname not in _LOCAL

    @classmethod
    def from_environment(cls) -> "OllamaEmbedder":
        size = os.getenv("FACTSHIELD_EMBEDDING_DIMENSIONS", "").strip()
        return cls(
            os.getenv("FACTSHIELD_OLLAMA_URL") or "http://127.0.0.1:11434",
            os.getenv("FACTSHIELD_EMBEDDING_MODEL") or "qwen3-embedding:0.6b", token=os.getenv("FACTSHIELD_OLLAMA_TOKEN", "").strip(),
            api=os.getenv("FACTSHIELD_EMBEDDING_API", "").strip().lower() or "ollama", dimensions=int(size) if size else None,
        )

    def _post(self, texts: list[str]) -> requests.Response:
        """Send one request, and once more after a short outage. Repeating it changes nothing on the server."""
        for attempt in (1, 2):
            try:
                response = requests.post(
                    self._url, json={"model": self.model, "input": texts}, timeout=(2, self._timeout),
                    allow_redirects=False,  # a redirect could carry claims and the token to another address
                    **self._options,
                )
                if response.status_code not in {502, 503, 504} or attempt == 2:
                    return response
            except requests.ConnectionError:
                # Not repeated after a timeout: the visitor would wait twice as long.
                if attempt == 2 or urlsplit(self._url).hostname in _LOCAL:
                    raise
            time.sleep(self._retry_delay)
        raise AssertionError("unreachable")

    def _embed(self, texts: list[str]) -> list[list[float]]:
        if self._unsafe:
            raise ProviderUnavailable("FACTSHIELD_OLLAMA_TOKEN is sent only over https")
        try:
            response = self._post(texts)
            response.raise_for_status()
            if response.status_code != 200:
                raise ProviderUnavailable(f"The embedding provider answered with status {response.status_code}")
            answer = response.json()
            if self._api == "openai":
                items = sorted(answer["data"], key=lambda item: item["index"])
                if [item["index"] for item in items] != list(range(len(texts))):
                    raise ProviderUnavailable("The embedding provider returned an incomplete answer")
                vectors = [item["embedding"] for item in items]
            else:
                vectors = answer["embeddings"]
            model = answer.get("model", self.model)
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as error:
            raise ProviderUnavailable(f"Embedding request failed: {type(error).__name__}") from error
        if not isinstance(vectors, list) or len(vectors) != len(texts) or not all(isinstance(vector, list) and vector for vector in vectors):
            raise ProviderUnavailable("The embedding provider returned an incomplete answer")
        if model != self.model or len({len(vector) for vector in vectors}) != 1:
            # Vectors that cannot be compared must not get into the index.
            raise ProviderUnavailable("The embedding provider answered with another model or mixed sizes")
        if self._dimensions not in {None, len(vectors[0])}:
            raise ProviderUnavailable("The embedding provider answered with vectors of another size than configured")
        if not all(type(value) in (int, float) and math.isfinite(value) for vector in vectors for value in vector) or not all(map(any, vectors)):
            raise ProviderUnavailable("The embedding provider returned unusable numbers")
        # Every later answer must fit the first one, also without a configured size.
        self._dimensions = len(vectors[0])
        return vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [vector for start in range(0, len(texts), BATCH) for vector in self._embed(texts[start:start + BATCH])]

    def embed_query(self, text: str) -> list[float]:
        return self._embed([QUERY_PROMPT + text])[0]
