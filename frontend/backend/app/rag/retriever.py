"""Hybrid passage search: BM25 and embeddings, combined with Reciprocal Rank Fusion.

If embeddings are unavailable the search continues with keywords and says so.
"""

from __future__ import annotations

import threading
from typing import Callable

from app.evidence.claims import normalize_for_match
from app.rag.chunker import chunk_article
from app.rag.config import SearchSettings, data_dir
from app.rag.embeddings import Embedder, OllamaEmbedder, ProviderUnavailable
from app.rag.models import Article, Chunk, ComponentStatus, RankedChunk, SearchResponse
from app.rag.reranker import OnnxReranker, Reranker
from app.rag.store import EvidenceStore, keyword_coverage
from app.rag.vector_store import ChromaIndex, SqliteIndex, open_vector_index

Ranking = list[tuple[str, float]]


def reciprocal_rank_fusion(rankings: list[tuple[Ranking, float]], k: int = 60) -> Ranking:
    """Combine (ranking, weight) pairs by rank only, because their scores are not comparable."""
    scores: dict[str, float] = {}
    for ranking, weight in rankings:
        for rank, (key, _) in enumerate(ranking, start=1):
            scores[key] = scores.get(key, 0.0) + weight / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


class HybridRetriever:
    def __init__(
        self, store: EvidenceStore, embedder: Embedder | None = None,
        open_index: Callable[[], ChromaIndex | SqliteIndex] | None = None, settings: SearchSettings = SearchSettings(),
        reranker: Reranker | None = None,
    ):
        self._reranker = reranker
        self._store, self._embedder, self._open_index, self._settings = store, embedder, open_index, settings
        self._index: ChromaIndex | SqliteIndex | None = None
        self._lock = threading.Lock()
        store.on_delete = self._forget

    @classmethod
    def from_environment(cls, store: EvidenceStore) -> "HybridRetriever":
        embedder = OllamaEmbedder.from_environment()
        return cls(store, embedder, lambda: open_vector_index(data_dir(), embedder.model), reranker=OnnxReranker.from_environment())

    def _vectors(self) -> ChromaIndex | SqliteIndex:
        if self._embedder is None or self._open_index is None:
            raise ProviderUnavailable("Semantic search is not configured")
        if self._index is None:
            self._index = self._open_index()
        return self._index

    def _forget(self, chunk_ids: list[str]) -> None:
        try:
            with self._lock:
                self._vectors().delete(chunk_ids)
        except ProviderUnavailable:
            pass  # search ignores vectors whose passage is gone, and the next sync removes them

    def index(self, article: Article) -> int:
        """Store an article's passages and return how many it has."""
        return self.index_all([article])

    def index_all(self, articles: list[Article]) -> int:
        chunks = [chunk for article in articles for chunk in chunk_article(article)]
        self._store.add_chunks(chunks)
        if chunks:
            try:
                self.sync_vectors()
            except ProviderUnavailable as error:
                print(f"Semantic index not updated: {error}")
        return len(chunks)

    def sync_vectors(self) -> int:
        """Embed every stored passage that has no vector yet, including those missed in an outage."""
        with self._lock:
            index = self._vectors()
            stored, indexed = self._store.chunk_ids(), index.ids()
            index.delete(sorted(indexed - set(stored)))
            missing = [chunk_id for chunk_id in stored if chunk_id not in indexed]
            for start in range(0, len(missing), 64):
                chunks = list(self._store.get_chunks(missing[start:start + 64]).values())
                if chunks:
                    index.add(chunks, self._embedder.embed_documents([_document(chunk) for chunk in chunks]))
            return len(missing)

    def search(
        self, query: str, limit: int = 8, article_ids: list[str] | None = None, publisher: str | None = None
    ) -> SearchResponse:
        settings, wanted = self._settings, limit
        if self._reranker:
            limit = max(limit, settings.rerank_candidates)
        count = max(settings.candidates, limit)
        keyword = self._store.keyword_search(query, count, article_ids, publisher)
        semantic: Ranking = []
        status = ComponentStatus.OK
        if article_ids != []:
            try:
                index = self._vectors()
                if index.count() < self._store.chunk_count():
                    status = ComponentStatus.PARTIAL
                semantic = index.search(self._embedder.embed_query(query), count, article_ids, publisher)
            except ProviderUnavailable as error:
                print(f"Semantic search unavailable: {error}")
                status = ComponentStatus.UNAVAILABLE
        chunks = self._store.get_chunks({key for key, _ in keyword + semantic})
        if semantic:
            keyword = [
                (key, score) for key, score in keyword
                if key in chunks and keyword_coverage(query, chunks[key].chunk_text) >= settings.min_keyword_coverage
            ]
        fused = reciprocal_rank_fusion(
            [(keyword, settings.keyword_weight), (semantic, settings.semantic_weight)], settings.rrf_k
        )
        places = [{key: (rank, score) for rank, (key, score) in enumerate(ranking, 1)} for ranking in (keyword, semantic)]
        results: dict[str, RankedChunk] = {}
        for key, score in fused:
            chunk = chunks.get(key)
            if chunk is None:
                continue
            same = results.get(normalize_for_match(chunk.chunk_text))
            if same:
                if chunk.article_id != same.chunk.article_id and chunk.article_id not in same.also_in:
                    same.also_in.append(chunk.article_id)
                continue
            if len(results) >= limit:
                continue  # keep going only to complete also_in
            (keyword_rank, keyword_score), (semantic_rank, semantic_score) = (
                place.get(key, (None, None)) for place in places
            )
            results[normalize_for_match(chunk.chunk_text)] = RankedChunk(
                chunk=chunk, rrf_score=score, keyword_rank=keyword_rank, keyword_score=keyword_score,
                semantic_rank=semantic_rank, semantic_score=semantic_score,
            )
        found, reranking = self._rerank(query, list(results.values()))
        return SearchResponse(
            query=query, results=found[:wanted], keyword_search=ComponentStatus.OK, semantic_search=status, reranking=reranking
        )

    def _rerank(self, query: str, found: list[RankedChunk]) -> tuple[list[RankedChunk], ComponentStatus | None]:
        """Order the passages by the cross-encoder. Without one, or if it fails, keep the order of rank fusion."""
        if self._reranker is None:
            return found, None
        try:
            for item, score in zip(found, self._reranker.score(query, [item.chunk.chunk_text for item in found]), strict=True):
                item.rerank_score = score
        except ProviderUnavailable as error:
            print(f"Reranking unavailable: {error}")
            return found, ComponentStatus.UNAVAILABLE
        return sorted(found, key=lambda item: -item.rerank_score), ComponentStatus.OK


def _document(chunk: Chunk) -> str:
    """The headline gives a passage its subject; it is embedded but never quoted as its text."""
    return f"{chunk.title}\n{chunk.chunk_text}" if chunk.title else chunk.chunk_text
