"""Vector index in ChromaDB. The package is optional: see requirements-rag.txt."""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.rag.embeddings import ProviderUnavailable
from app.rag.models import Chunk


class ChromaIndex:
    def __init__(self, path: Path | str, model: str):
        try:
            import chromadb
            from chromadb.config import Settings

            client = chromadb.PersistentClient(str(path), Settings(anonymized_telemetry=False))
            # One collection per model, because their vectors cannot be mixed.
            self._collection = client.get_or_create_collection(
                "passages_" + hashlib.sha256(model.encode()).hexdigest()[:12],
                configuration={"hnsw": {"space": "cosine"}}, embedding_function=None,
            )
        except Exception as error:  # missing package, damaged index or unwritable folder
            raise ProviderUnavailable(f"ChromaDB is not available: {type(error).__name__}") from error

    def ids(self) -> set[str]:
        return set(self._call("get", include=[])["ids"])

    def count(self) -> int:
        return self._call("count")

    def add(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        self._call(
            "upsert", ids=[chunk.chunk_id for chunk in chunks], embeddings=vectors,
            metadatas=[
                {"article_id": chunk.article_id, "publisher": chunk.publisher or "", "chunk_index": chunk.chunk_index,
                 "publication_date": chunk.publication_date or ""}
                for chunk in chunks
            ],
        )

    def delete(self, chunk_ids: list[str]) -> None:
        if chunk_ids:
            self._call("delete", ids=chunk_ids)

    def search(
        self, vector: list[float], limit: int, article_ids: list[str] | None = None, publisher: str | None = None
    ) -> list[tuple[str, float]]:
        """Return (chunk id, cosine similarity), best first."""
        filters = []
        if article_ids is not None:
            filters.append({"article_id": {"$in": article_ids}})
        if publisher is not None:
            filters.append({"publisher": publisher})
        where = {"$and": filters} if len(filters) > 1 else (filters[0] if filters else None)
        found = self._call("query", query_embeddings=[vector], n_results=limit, where=where, include=["distances"])
        results = [(chunk_id, 1 - distance) for chunk_id, distance in zip(found["ids"][0], found["distances"][0])]
        return sorted(results, key=lambda item: (-item[1], item[0]))

    def _call(self, method: str, **arguments):
        try:
            return getattr(self._collection, method)(**arguments)
        except Exception as error:
            raise ProviderUnavailable(f"ChromaDB {method} failed: {type(error).__name__}") from error
