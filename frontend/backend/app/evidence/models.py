"""Data structures shared by the Evidence Explorer pipeline and its API."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, field_validator

MAX_INPUT_CHARS = 8000


class Verdict(str, Enum):
    SUPPORTED = "SUPPORTED"
    REFUTED = "REFUTED"
    MISLEADING = "MISLEADING"
    UNVERIFIED = "UNVERIFIED"


class Stance(str, Enum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    CONTEXT = "context"


class SearchStatus(str, Enum):
    RESULTS_FOUND = "RESULTS_FOUND"
    NO_MATCHES = "NO_MATCHES"
    SEARCH_UNAVAILABLE = "SEARCH_UNAVAILABLE"
    NO_CLAIMS = "NO_CLAIMS"


class InvestigateRequest(BaseModel):
    text: str = Field(max_length=MAX_INPUT_CHARS)

    @field_validator("text")
    @classmethod
    def text_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Please provide a claim or article to investigate.")
        return value


class ExtractedClaim(BaseModel):
    text: str
    # Verbatim passage of the submitted text that the claim was derived from.
    excerpt: str


class EvidenceSource(BaseModel):
    """One retrieved document. Every field comes from retrieval, never from the LLM."""

    id: str
    title: str
    publisher: str
    url: str
    published_at: str | None = None  # ISO 8601; None when the feed date is unusable
    retrieved_at: str
    snippet: str
    query_used: str


class EvidenceItem(BaseModel):
    """A verified verbatim quote from one source and its relation to a claim."""

    source_id: str
    stance: Stance
    quote: str


class ClaimInvestigation(BaseModel):
    id: str
    text: str
    excerpt: str
    verdict: Verdict
    explanation: str
    conflicting_evidence: bool = False
    evidence: list[EvidenceItem] = []
    limitations: list[str] = []
    search_status: SearchStatus
    search_queries: list[str] = []


class Investigation(BaseModel):
    verdict: Verdict
    explanation: str
    claims: list[ClaimInvestigation]
    sources: list[EvidenceSource]
    search_status: SearchStatus
    # Phase 1 evidence is limited to what the news feed exposes.
    evidence_scope: str = "headline_and_snippet"
    checked_at: str
    note: str = (
        "AI-assisted preliminary assessment based on news headlines and snippets, not full "
        "articles. It is not an official fact-check verdict. Open the sources to verify context."
    )
