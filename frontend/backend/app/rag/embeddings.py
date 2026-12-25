"""Text embeddings from a replaceable provider outside the API process."""

from __future__ import annotations

import os
from typing import Protocol

import requests

BATCH = 16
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
    def __init__(self, url: str = "http://127.0.0.1:11434", model: str = "qwen3-embedding:0.6b", timeout: float = 60):
        self._url, self.model, self._timeout = url.rstrip("/") + "/api/embed", model, timeout

    @classmethod
    def from_environment(cls) -> "OllamaEmbedder":
        return cls(
            os.getenv("FACTSHIELD_OLLAMA_URL") or "http://127.0.0.1:11434",
            os.getenv("FACTSHIELD_EMBEDDING_MODEL") or "qwen3-embedding:0.6b",
        )

    def _embed(self, texts: list[str]) -> list[list[float]]:
        try:
            response = requests.post(
                self._url, json={"model": self.model, "input": texts}, timeout=(2, self._timeout)
            )
            response.raise_for_status()
            vectors = response.json()["embeddings"]
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            raise ProviderUnavailable(f"Embedding request failed: {type(error).__name__}") from error
        if len(vectors) != len(texts) or not all(vectors):
            raise ProviderUnavailable("The embedding provider returned an incomplete answer")
        return vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [vector for start in range(0, len(texts), BATCH) for vector in self._embed(texts[start:start + BATCH])]

    def embed_query(self, text: str) -> list[float]:
        return self._embed([QUERY_PROMPT + text])[0]
