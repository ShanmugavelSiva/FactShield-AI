"""M4: light passage selection. This is NOT a cross-encoder and does not judge meaning.

It takes the order that BM25, embeddings and rank fusion produced, drops near-copies, and makes
sure that one publisher does not fill all the places. It needs no model and no extra memory.
"""

from __future__ import annotations

import re

from urllib.parse import urlsplit

from app.evidence.claims import normalize_for_match
from app.rag.models import CitedEvidence, EvidenceKind, ExtractionStatus, PublisherCheck, RankedChunk, SourceReport

MAX_PER_PUBLISHER = 3
SAME_TEXT = 0.8
CONFIRMING_PUBLISHERS = 3


# Words that tell editions of one publisher apart: "BBC" and "BBC News தமிழ்" are the same source.
_EDITION = re.compile(r"\b(?:news|online|live|tamil|hindi|telugu|malayalam|kannada|english|the)\b|தமிழ்|செய்திகள்|\.(?:com|in|org|net)\b")


def publisher_key(name: str | None, fallback: str = "") -> str:
    """The same key for editions of one publisher. Shared owners with different names are not known."""
    flat = normalize_for_match(name).split(" - ")[0].split(" | ")[0]
    short = " ".join(_EDITION.sub(" ", flat).split())
    return short or flat or fallback


def site_of(url: str) -> str:
    """The registered name: "bbc.com" for www.bbc.com, "example.co.in" for news.example.co.in."""
    labels = (urlsplit(url).hostname or "").lower().split(".")
    second_level = len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in {"co", "com", "org", "net", "gov", "ac", "edu"}
    return ".".join(labels[-3 if second_level else -2:])


def check_publishers(deciding: list[CitedEvidence], sources: dict[str, SourceReport]) -> PublisherCheck:
    """Count separate publishers from the stored source records, not from what an answer says about them."""
    groups: list[tuple[str, set[str]]] = []
    headlines: list[str] = []
    for source_id in dict.fromkeys(item.source_id for item in deciding):
        source = sources[source_id]
        name = source.publisher or site_of(source.url)
        has_sentence = any(
            item.source_id == source_id and item.kind is EvidenceKind.ARTICLE_SENTENCE for item in deciding
        )
        if source.extraction_status is not ExtractionStatus.FULL_ARTICLE or not source.content_hash:
            headlines.append(name)
            continue
        # A repeated agency text, a second edition and a second page of one site are not another publisher.
        identity = {f"name:{publisher_key(source.publisher, site_of(source.url))}", f"site:{site_of(source.url)}",
                    f"text:{source.same_text_as or source_id}"}
        if not has_sentence:
            continue
        same = [group for group in groups if group[1] & identity]
        groups = [group for group in groups if group not in same]
        groups.append((same[0][0] if same else name, identity.union(*(known for _, known in same))))
    names = [name for name, _ in groups]
    return PublisherCheck(
        required=CONFIRMING_PUBLISHERS, passed=len(names) >= CONFIRMING_PUBLISHERS, full_articles=names, headline_only=headlines,
    )


def _shingles(text: str) -> set[tuple[str, ...]]:
    words = normalize_for_match(text).split()
    return {tuple(words[index:index + 4]) for index in range(max(1, len(words) - 3))}


def is_near_copy(text: str, other: str, share: float = 0.6, min_words: int = 25) -> bool:
    """True if most of the shorter text is in the longer one word for word, as in agency reports."""
    first, second = _shingles(text), _shingles(other)
    smaller = min(len(first), len(second))
    return smaller >= min_words and len(first & second) >= share * smaller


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
        publisher = publisher_key(item.chunk.publisher, item.chunk.article_id)
        if per_publisher.get(publisher, 0) >= MAX_PER_PUBLISHER:
            postponed.append(item)
            continue
        per_publisher[publisher] = per_publisher.get(publisher, 0) + 1
        chosen.append(item)
    # Places that no other publisher can fill are given back.
    return (chosen + postponed)[:limit]
