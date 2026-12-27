"""Limits for article ingestion, in one place so they can be tuned and tested."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def rag_enabled() -> bool:
    return os.getenv("FACTSHIELD_RAG_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def radar_enabled() -> bool:
    return os.getenv("FACTSHIELD_RADAR_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def data_dir() -> Path:
    """Where the evidence database lives. On hosts without a disk it is lost at every restart."""
    return Path(os.getenv("FACTSHIELD_RAG_DATA") or Path(__file__).resolve().parents[1] / "data" / "rag")


@dataclass(frozen=True)
class SearchSettings:
    # Passages taken from each ranking before they are combined.
    candidates: int = 30
    # Passages that the optional cross-encoder reads for each question.
    rerank_candidates: int = 20
    # Standard RRF constant: a higher value makes the top ranks matter less.
    rrf_k: int = 60
    semantic_weight: float = 1.0
    keyword_weight: float = 1.0
    # When both methods run, BM25 votes only for passages with at least this share of the query's
    # words. Otherwise stray matches outvote the right passage when it is in another language.
    min_keyword_coverage: float = 0.5


@dataclass(frozen=True)
class InvestigationLimits:
    results_per_claim: int = 5
    max_articles: int = 6
    # Articles not started within this time are used by headline only.
    article_seconds: float = 45
    passages_per_claim: int = 6
    # Upper limit for the text sent to Gemini in one request.
    max_evidence_chars: int = 40_000


@dataclass(frozen=True)
class FollowUpLimits:
    passages: int = 6
    points: int = 5
    # Earlier questions sent along, so that "and the other one?" can be understood.
    history: int = 4
    max_chars: int = 25_000


@dataclass(frozen=True)
class CompareLimits:
    max_chars: int = 15_000
    points: int = 12
    entities: int = 15


@dataclass(frozen=True)
class CaseLimits:
    keep_seconds: float = 90 * 86_400
    max_per_owner: int = 200
    max_questions: int = 50
    share_seconds: float = 30 * 86_400


@dataclass(frozen=True)
class JobLimits:
    # A job whose worker has not reported for this long is taken over.
    lease_seconds: float = 60
    # Each start uses news searches again, so an interrupted job is continued only once.
    attempts: int = 2
    per_owner: int = 3
    everyone: int = 30
    keep_seconds: float = 86_400


@dataclass(frozen=True)
class FetchLimits:
    connect_timeout: float = 5
    read_timeout: float = 8
    # Hard stop for one request, so a server that sends one byte at a time cannot hold a worker.
    total_timeout: float = 20
    max_page_bytes: int = 2_000_000
    # Google News article pages were about 1.1 MB in the M0 check.
    max_google_bytes: int = 3_000_000
    max_robots_bytes: int = 500_000
    max_redirects: int = 5
    retry_delay: float = 1
    host_interval: float = 1
    google_interval: float = 2
    host_wait: float = 15
    default_cooldown: float = 60
    max_cooldown: float = 3600
    robots_ttl: float = 86_400


@dataclass(frozen=True)
class ChunkLimits:
    # About 200 to 300 English tokens. Start a new passage at the next paragraph after target_chars.
    target_chars: int = 700
    max_chars: int = 1200
    min_chars: int = 200
    overlap_sentences: int = 1
    max_overlap_chars: int = 300


@dataclass(frozen=True)
class IngestLimits:
    # Shorter extractions are usually a teaser, a caption or a cookie notice.
    min_article_chars: int = 400
    # Parsing one very large page can briefly need over 100 MB.
    max_concurrent: int = 2
    # A full article is reused without a new request for this long.
    fresh_seconds: float = 6 * 3600
    # Publisher text is deleted after this long.
    keep_seconds: float = 30 * 86_400
    max_articles: int = 5000
    link_ttl: float = 7 * 86_400
    max_links: int = 2000
