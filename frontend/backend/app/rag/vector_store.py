"""Vector indexes: ChromaDB if it is installed (requirements-rag.txt), otherwise a small SQLite one.

The small index compares the query with every candidate passage. That is exact, and quick enough
because an investigation searches only the few articles it has read.
"""

from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
import threading
from pathlib import Path

import numpy as np

from app.rag.embeddings import ProviderUnavailable
from app.rag.models import Chunk


def open_vector_index(folder: Path | str, model: str) -> ChromaIndex | SqliteIndex:
    if importlib.util.find_spec("chromadb"):
        return ChromaIndex(Path(folder) / "chroma", model)
    return SqliteIndex(Path(folder) / f"vectors-{_model_key(model)}.db")


def _model_key(model: str) -> str:
    # Vectors from different models cannot be mixed.
    return hashlib.sha256(model.encode()).hexdigest()[:12]


class ChromaIndex:
    def __init__(self, path: Path | str, model: str):
        try:
            import chromadb
            from chromadb.config import Settings

            client = chromadb.PersistentClient(str(path), Settings(anonymized_telemetry=False))
            self._collection = client.get_or_create_collection(
                "passages_" + _model_key(model),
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


class SqliteIndex:
    BLOCK = 2048

    def __init__(self, path: Path | str):
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self._lock = threading.RLock()
            self._db = sqlite3.connect(path, check_same_thread=False)
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS vectors "
                "(chunk_id TEXT PRIMARY KEY, article_id TEXT NOT NULL, publisher TEXT NOT NULL, vector BLOB NOT NULL)"
            )
            self._db.execute("CREATE INDEX IF NOT EXISTS vectors_article ON vectors(article_id)")
        except (sqlite3.Error, OSError) as error:
            raise ProviderUnavailable(f"The vector index is not available: {type(error).__name__}") from error

    def __del__(self):
        if hasattr(self, "_db"):
            self._db.close()

    def _run(self, sql: str, rows: list | None = None, values: tuple | list = ()) -> list[tuple]:
        try:
            with self._lock, self._db:
                if rows is not None:
                    self._db.executemany(sql, rows)
                    return []
                return self._db.execute(sql, values).fetchall()
        except sqlite3.Error as error:
            raise ProviderUnavailable(f"The vector index failed: {type(error).__name__}") from error

    def ids(self) -> set[str]:
        return {row[0] for row in self._run("SELECT chunk_id FROM vectors")}

    def count(self) -> int:
        return self._run("SELECT count(*) FROM vectors")[0][0]

    def add(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        self._run("INSERT OR REPLACE INTO vectors VALUES (?, ?, ?, ?)", [
            (chunk.chunk_id, chunk.article_id, chunk.publisher or "", _unit(vector).tobytes())
            for chunk, vector in zip(chunks, vectors)
        ])

    def delete(self, chunk_ids: list[str]) -> None:
        self._run("DELETE FROM vectors WHERE chunk_id = ?", [(chunk_id,) for chunk_id in chunk_ids])

    def search(
        self, vector: list[float], limit: int, article_ids: list[str] | None = None, publisher: str | None = None
    ) -> list[tuple[str, float]]:
        """Return (chunk id, cosine similarity), best first."""
        query, filters, values = _unit(vector), ["chunk_id > ?"], []
        if article_ids is not None:
            filters.append(f"article_id IN ({', '.join('?' * len(article_ids))})")
            values += article_ids
        if publisher is not None:
            filters.append("publisher = ?")
            values.append(publisher)
        sql = f"SELECT chunk_id, vector FROM vectors WHERE {' AND '.join(filters)} ORDER BY chunk_id LIMIT {self.BLOCK}"
        best: list[tuple[str, float]] = []
        last = ""
        # In blocks, so that a large index is never in memory as a whole.
        while rows := self._run(sql, values=[last, *values]):
            if any(len(row[1]) != query.nbytes for row in rows):
                raise ProviderUnavailable("The vector index has vectors of another size")
            scores = np.frombuffer(b"".join(row[1] for row in rows), dtype=np.float32).reshape(len(rows), -1) @ query
            best += [(row[0], float(score)) for row, score in zip(rows, scores)]
            best = sorted(best, key=lambda item: (-item[1], item[0]))[:limit]
            last = rows[-1][0]
        return best


def _unit(vector: list[float]) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float32)
    size = float(np.linalg.norm(array))
    if not np.isfinite(size) or size == 0:
        raise ProviderUnavailable("The embedding provider returned an unusable vector")
    return array / size
