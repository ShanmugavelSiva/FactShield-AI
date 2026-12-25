"""Data structures for article ingestion."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, field_validator

from app.evidence.models import EvidenceItem, SearchStatus, Verdict


class ExtractionStatus(str, Enum):
    FULL_ARTICLE = "FULL_ARTICLE"
    # The title is known but the article text is not. Never usable as full-text evidence.
    HEADLINE_ONLY = "HEADLINE_ONLY"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    # The publisher does not let this client read the page. The title may still be known.
    ACCESS_RESTRICTED = "ACCESS_RESTRICTED"
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"


class FailureReason(str, Enum):
    INVALID_URL = "INVALID_URL"
    UNSAFE_URL = "UNSAFE_URL"
    LINK_UNRESOLVED = "LINK_UNRESOLVED"
    DNS_FAILED = "DNS_FAILED"
    CONNECTION_FAILED = "CONNECTION_FAILED"
    TIMEOUT = "TIMEOUT"
    HOST_BUSY = "HOST_BUSY"
    TOO_MANY_REDIRECTS = "TOO_MANY_REDIRECTS"
    ACCESS_DENIED = "ACCESS_DENIED"
    NOT_FOUND = "NOT_FOUND"
    RATE_LIMITED = "RATE_LIMITED"
    SERVER_ERROR = "SERVER_ERROR"
    HTTP_ERROR = "HTTP_ERROR"
    ROBOTS_DISALLOWED = "ROBOTS_DISALLOWED"
    NOT_HTML = "NOT_HTML"
    TOO_LARGE = "TOO_LARGE"
    BOT_CHECK = "BOT_CHECK"
    PAYWALLED = "PAYWALLED"
    NO_ARTICLE_TEXT = "NO_ARTICLE_TEXT"
    TIME_LIMIT = "TIME_LIMIT"


RESTRICTED = {
    FailureReason.ACCESS_DENIED, FailureReason.PAYWALLED, FailureReason.BOT_CHECK, FailureReason.ROBOTS_DISALLOWED,
}


class ArticleRequest(BaseModel):
    url: str = Field(min_length=1, max_length=4000)


class ArticleRecord(BaseModel):
    """What is known about one article, without its text."""

    article_id: str
    original_url: str
    # Where the publisher served the page, after resolving links and redirects.
    final_url: str | None = None
    canonical_url: str | None = None
    publisher: str | None = None
    title: str | None = None
    author: str | None = None
    description: str | None = None
    # ISO 8601, as stated by the page. None when missing or invalid; never the fetch time.
    publication_date: str | None = None
    fetched_at: str
    extraction_status: ExtractionStatus
    extraction_method: str | None = None
    content_hash: str | None = None
    # Id of an earlier article with identical text, so a syndicated copy is not counted twice.
    duplicate_of: str | None = None
    failure_reason: FailureReason | None = None
    http_status: int | None = None
    retry_after_seconds: int | None = None


class Article(ArticleRecord):
    # Set only when extraction_status is FULL_ARTICLE. Paragraphs are separated by newlines.
    article_text: str | None = None


class ArticleSummary(ArticleRecord):
    """API view: a short preview instead of the publisher's whole text."""

    text_length: int = 0
    passages: int = 0
    text_preview: str | None = None


class Chunk(BaseModel):
    """One passage. It carries its source, so attribution survives storage and ranking."""

    chunk_id: str
    article_id: str
    publisher: str | None = None
    title: str | None = None
    canonical_url: str | None = None
    publication_date: str | None = None
    chunk_index: int
    chunk_text: str
    # chunk_text is article_text[start:end].
    start: int
    end: int
    # Whole sentences only. A piece of an over-long sentence is searchable but not quotable.
    sentences: list[str] = []


class ComponentStatus(str, Enum):
    OK = "OK"
    # Working, but some passages were stored during an outage and are not indexed yet.
    PARTIAL = "PARTIAL"
    # Not installed or not reachable. Results are still valid, but come from fewer methods.
    UNAVAILABLE = "UNAVAILABLE"


class RankedChunk(BaseModel):
    """One search result. The scores order passages; none of them says a claim is true."""

    chunk: Chunk
    rrf_score: float
    keyword_rank: int | None = None
    keyword_score: float | None = None
    semantic_rank: int | None = None
    semantic_score: float | None = None
    # Other articles that contain the same passage, so copies are not counted as confirmation.
    also_in: list[str] = []


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    article_ids: list[str] | None = Field(default=None, max_length=100)
    publisher: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=8, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Please provide a search query.")
        return value.strip()


class SearchResponse(BaseModel):
    query: str
    results: list[RankedChunk]
    keyword_search: ComponentStatus
    semantic_search: ComponentStatus
    note: str = "Results are ordered by relevance. Relevance does not show that a claim is true."


class EvidenceKind(str, Enum):
    ARTICLE_SENTENCE = "ARTICLE_SENTENCE"
    HEADLINE = "HEADLINE"


class NumberedSentence(BaseModel):
    """One sentence that Gemini may cite. The id is the only thing it can return."""

    evidence_id: str
    source_id: str
    kind: EvidenceKind
    text: str
    # The sentence before it in the article, so that "he denied it" can be understood.
    context_before: str | None = None
    # Position in the article text. Headlines have none.
    chunk_id: str | None = None
    start: int | None = None
    end: int | None = None


class CitedEvidence(EvidenceItem):
    """A quote inserted by code from a numbered sentence."""

    evidence_id: str
    kind: EvidenceKind
    publisher: str | None = None
    url: str
    publication_date: str | None = None
    context_before: str | None = None
    chunk_id: str | None = None
    start: int | None = None
    end: int | None = None


class SourceReport(BaseModel):
    """How far each source could be read."""

    source_id: str
    article_id: str
    title: str | None = None
    publisher: str | None = None
    # The publisher's address if known, otherwise the news feed link.
    url: str
    publication_date: str | None = None
    # "page" if the article states the date, "feed" if only the news feed does.
    date_from: str | None = None
    extraction_status: ExtractionStatus
    failure_reason: FailureReason | None = None


class AssessmentStatus(str, Enum):
    ASSESSED = "ASSESSED"
    NO_EVIDENCE = "NO_EVIDENCE"
    # In the cases below nothing was judged, so the claim has no verdict at all.
    GEMINI_RATE_LIMITED = "GEMINI_RATE_LIMITED"
    GEMINI_UNAVAILABLE = "GEMINI_UNAVAILABLE"
    GEMINI_FAILED = "GEMINI_FAILED"
    INVALID_ANSWER = "INVALID_ANSWER"


class ClaimReport(BaseModel):
    id: str
    text: str
    excerpt: str
    verdict: Verdict | None = None
    assessment_status: AssessmentStatus
    explanation: str
    conflicting_evidence: bool = False
    evidence: list[CitedEvidence] = []
    limitations: list[str] = []
    search_status: SearchStatus
    search_queries: list[str] = []


class InvestigationReport(BaseModel):
    verdict: Verdict | None = None
    explanation: str
    claims: list[ClaimReport]
    sources: list[SourceReport]
    # None if there was no article text to search.
    semantic_search: ComponentStatus | None = None
    checked_at: str
    note: str = (
        "AI-assisted preliminary assessment. Quotes are copied from the sources by code, but choosing "
        "and interpreting them is automated. Open the sources to verify the context."
    )
