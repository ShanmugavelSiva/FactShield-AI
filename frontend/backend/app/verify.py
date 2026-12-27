"""The answer of POST /verify: what the evidence says about one statement.

It is built from an investigation, with full articles if they are switched on and with headlines
otherwise. Nothing here comes from the words of an AI: verdicts passed the evidence rules, quotes
were copied from the sources by code, and both are checked once more before they are sent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.evidence.models import Investigation, SearchStatus, Stance, Verdict

if TYPE_CHECKING:
    from app.rag.models import InvestigationReport

MAX_CLAIM_CHARS = 2000
NOTE = "AI-assisted preliminary assessment, not an official fact-check. Open the sources to verify the context."


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim: str = Field(max_length=MAX_CLAIM_CHARS)

    @field_validator("claim")
    @classmethod
    def claim_must_say_something(cls, value: str) -> str:
        value = " ".join(value.replace("\0", " ").split())
        if sum(char.isalpha() for char in value) < 3:
            raise ValueError("Please enter a claim to verify.")
        return value


class VerifiedQuote(BaseModel):
    stance: Stance
    # Exactly as it is written in the source.
    quote: str
    # True if the sentence is from an article that was read in full, false for a headline or a snippet.
    from_article: bool
    title: str | None = None
    publisher: str | None = None
    url: str
    publication_date: str | None = None


class VerifiedClaim(BaseModel):
    text: str
    result: Verdict
    explanation: str
    conflicting_evidence: bool = False
    evidence: list[VerifiedQuote] = []
    limitations: list[str] = []
    # Separate publishers whose full article is behind the result.
    full_article_publishers: list[str] = []


class Verification(BaseModel):
    claim: str
    result: Verdict
    explanation: str
    claims: list[VerifiedClaim]
    search_status: SearchStatus
    # "full_articles" or "headline_and_snippet"
    evidence_scope: str
    # Parts of the statement that could not be matched with its text, so nobody checked them.
    skipped_claims: list[str] = []
    created_at: str
    note: str = NOTE


class NotAssessed(Exception):
    """The AI service gave no answer for at least one claim, so there is no result."""


_NEEDED = {Verdict.SUPPORTED: {Stance.SUPPORTS}, Verdict.REFUTED: {Stance.CONTRADICTS}, Verdict.MISLEADING: {Stance.SUPPORTS, Stance.CONTRADICTS}}


def _is_web_address(url: str) -> bool:
    try:
        return urlsplit(url).scheme in {"http", "https"} and bool(urlsplit(url).hostname)
    except ValueError:
        return False


def _checked(claim: VerifiedClaim) -> VerifiedClaim:
    """The last check: a result needs a quote with a link on its side, whatever happened before."""
    claim.evidence = [item for item in claim.evidence if item.quote.strip() and _is_web_address(item.url)]
    stances = {item.stance for item in claim.evidence}
    if claim.result in _NEEDED and not stances & _NEEDED[claim.result]:
        claim.result, claim.full_article_publishers = Verdict.UNVERIFIED, []
        claim.explanation = "No quote with a link to its source backs a result, so the claim is not settled. That does not make it true or false."
    return claim


def _overall(verdicts: list[Verdict], proposed: Verdict, explanation: str, before: list[Verdict]) -> tuple[Verdict, str]:
    if verdicts == before:
        return proposed, explanation
    from app.evidence.assessment import overall_verdict
    return overall_verdict(verdicts)


def from_headlines(claim: str, found: Investigation) -> Verification:
    sources = {source.id: source for source in found.sources}
    claims = [
        _checked(VerifiedClaim(
            text=item.text, result=item.verdict, explanation=item.explanation, conflicting_evidence=item.conflicting_evidence,
            limitations=item.limitations, evidence=[
                VerifiedQuote(
                    stance=part.stance, quote=part.quote, from_article=False, title=sources[part.source_id].title,
                    publisher=sources[part.source_id].publisher, url=sources[part.source_id].url,
                    publication_date=sources[part.source_id].published_at,
                ) for part in item.evidence if part.source_id in sources
            ],
        )) for item in found.claims
    ]
    result, explanation = _overall([item.result for item in claims], found.verdict, found.explanation, [item.verdict for item in found.claims])
    return Verification(
        claim=claim, result=result, explanation=explanation, claims=claims, search_status=found.search_status,
        evidence_scope="headline_and_snippet", created_at=found.checked_at,
    )


def from_articles(claim: str, found: InvestigationReport) -> Verification:
    if any(item.verdict is None for item in found.claims):
        raise NotAssessed(next(item.explanation for item in found.claims if item.verdict is None))
    titles = {source.source_id: source.title for source in found.sources}
    claims = [
        _checked(VerifiedClaim(
            text=item.text, result=item.verdict, explanation=item.explanation, conflicting_evidence=item.conflicting_evidence,
            limitations=item.limitations, full_article_publishers=item.publisher_check.full_articles if item.publisher_check else [],
            evidence=[
                VerifiedQuote(
                    stance=part.stance, quote=part.quote, from_article=part.kind.value == "ARTICLE_SENTENCE",
                    title=titles.get(part.source_id), publisher=part.publisher, url=part.url, publication_date=part.publication_date,
                ) for part in item.evidence if part.source_id in titles
            ],
        )) for item in found.claims
    ]
    states = [item.search_status for item in found.claims]
    status = SearchStatus.NO_CLAIMS if not states else next(
        (state for state in (SearchStatus.RESULTS_FOUND, SearchStatus.SEARCH_UNAVAILABLE) if state in states), SearchStatus.NO_MATCHES,
    )
    result, explanation = _overall(
        [item.result for item in claims], found.verdict or Verdict.UNVERIFIED, found.explanation, [item.verdict for item in found.claims],
    )
    return Verification(
        claim=claim, result=result, explanation=explanation, claims=claims, search_status=status, evidence_scope="full_articles",
        skipped_claims=found.skipped_claims, created_at=found.checked_at,
    )
