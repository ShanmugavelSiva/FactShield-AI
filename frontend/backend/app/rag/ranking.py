"""M4: light passage selection. This is NOT a cross-encoder and does not judge meaning.

It takes the order that BM25, embeddings and rank fusion produced, drops near-copies, and makes
sure that one publisher does not fill all the places. It needs no model and no extra memory.
"""

from __future__ import annotations

from app.evidence.claims import normalize_for_match
from app.rag.models import RankedChunk

MAX_PER_PUBLISHER = 3
SAME_TEXT = 0.8


def _shingles(text: str) -> set[tuple[str, ...]]:
    words = normalize_for_match(text).split()
    return {tuple(words[index:index + 4]) for index in range(max(1, len(words) - 3))}


def select_passages(ranked: list[RankedChunk], limit: int) -> list[RankedChunk]:
    chosen: list[RankedChunk] = []
    postponed: list[RankedChunk] = []
    seen: list[set] = []
    per_publisher: dict[str, int] = {}
    for item in ranked:
        words = _shingles(item.chunk.chunk_text)
        if any(len(words & other) >= SAME_TEXT * min(len(words), len(other)) for other in seen):
            continue
        seen.append(words)
        publisher = (item.chunk.publisher or item.chunk.article_id).casefold()
        if per_publisher.get(publisher, 0) >= MAX_PER_PUBLISHER:
            postponed.append(item)
            continue
        per_publisher[publisher] = per_publisher.get(publisher, 0) + 1
        chosen.append(item)
    # Places that no other publisher can fill are given back.
    return (chosen + postponed)[:limit]
