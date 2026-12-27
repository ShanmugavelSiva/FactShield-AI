"""Data structures for article ingestion."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, field_validator, model_validator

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
    rerank_score: float | None = None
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
    # None if the optional cross-encoder is not switched on.
    reranking: ComponentStatus | None = None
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
    # The sentence before it in the article, so that "he denied it" can be understood. None if the
    # text before it is missing.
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
    # Shows whether the stored article is still the text that was assessed.
    content_hash: str | None = None
    # The earlier source whose text this one largely repeats, for example the same agency report.
    same_text_as: str | None = None


class AssessmentStatus(str, Enum):
    ASSESSED = "ASSESSED"
    NO_EVIDENCE = "NO_EVIDENCE"
    # In the cases below nothing was judged, so the claim has no verdict at all.
    GEMINI_RATE_LIMITED = "GEMINI_RATE_LIMITED"
    GEMINI_UNAVAILABLE = "GEMINI_UNAVAILABLE"
    GEMINI_FAILED = "GEMINI_FAILED"
    INVALID_ANSWER = "INVALID_ANSWER"


class PublisherCheck(BaseModel):
    """Do enough separate publishers settle the claim, each with an article that was read in full?"""

    required: int
    passed: bool
    # One name for each separate publisher whose full article has a sentence behind the verdict.
    full_articles: list[str] = []
    # Sources behind the verdict that do not count, because only their headline is known.
    headline_only: list[str] = []
    # Always this. Two names or two sites can belong to one company, and nothing here can check that.
    ownership: str = "NOT_VERIFIED"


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
    # Publishers with different texts behind the verdict. Whether they share an owner or an agency is not known.
    publishers: int = 0
    # None if the claim was not settled, and in reports saved before this check existed.
    publisher_check: PublisherCheck | None = None
    search_status: SearchStatus
    search_queries: list[str] = []


class InvestigationReport(BaseModel):
    verdict: Verdict | None = None
    explanation: str
    claims: list[ClaimReport]
    sources: list[SourceReport]
    # None if there was no article text to search.
    semantic_search: ComponentStatus | None = None
    # Claims the AI proposed that could not be matched with the submitted text, so nobody checked them.
    skipped_claims: list[str] = []
    checked_at: str
    note: str = (
        "AI-assisted preliminary assessment. Quotes are copied from the sources by code, but choosing "
        "and interpreting them is automated. Open the sources to verify the context."
    )


class InvestigationRequest(BaseModel):
    """A claim or article text, or the address of an article. Exactly one of them."""

    text: str | None = Field(default=None, max_length=8000)
    url: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def exactly_one(self):
        self.text = (self.text or "").strip() or None
        self.url = (self.url or "").strip() or None
        if (self.text is None) == (self.url is None):
            raise ValueError("Send either a text or a URL.")
        return self


class Submission(BaseModel):
    """What the user sent, unchanged. For a URL, what was read from it."""

    kind: str
    text: str | None = None
    url: str | None = None
    title: str | None = None
    publisher: str | None = None
    publication_date: str | None = None
    # The article is longer than what was split into claims.
    shortened: bool = False


class MlSignal(BaseModel):
    """The old classifier's view of the writing style. It never influences a verdict."""

    prediction: str
    confidence: float
    explanation: str


class TimelineKind(str, Enum):
    PUBLISHED = "PUBLISHED"
    # A complete date written in a quoted sentence.
    MENTIONED = "MENTIONED"


class TimelineEntry(BaseModel):
    date: str
    kind: TimelineKind
    source_id: str
    text: str
    publisher: str | None = None
    url: str


class Timeline(BaseModel):
    entries: list[TimelineEntry] = []
    undated: list[str] = []


class SavedInvestigation(BaseModel):
    id: str
    created_at: str
    title: str
    submission: Submission
    report: InvestigationReport
    timeline: Timeline
    ml_signal: MlSignal | None = None
    suggested_questions: list[str] = []


class CaseSummary(BaseModel):
    """One line in the history."""

    id: str
    kind: str
    created_at: str
    title: str
    verdict: Verdict | None = None
    claims: int = 0
    sources: int = 0
    shared: bool = False


class ReferenceKind(str, Enum):
    ARTICLE_SENTENCE = "ARTICLE_SENTENCE"
    HEADLINE = "HEADLINE"
    # Facts about a source: publisher, date and how much of it could be read.
    SOURCE = "SOURCE"
    # This investigation's own result for one claim.
    ASSESSMENT = "ASSESSMENT"


class Reference(BaseModel):
    """What an answer refers to. The text is always inserted by code."""

    ref_id: str
    kind: ReferenceKind
    text: str
    stance: str | None = None
    publisher: str | None = None
    url: str | None = None
    publication_date: str | None = None


class AnswerPoint(BaseModel):
    text: str
    references: list[Reference]


class AnswerStatus(str, Enum):
    ANSWERED = "ANSWERED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class QuestionRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)

    @field_validator("question")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Please enter a question.")
        return value


class Exchange(BaseModel):
    """One question and its answer."""

    id: str
    asked_at: str
    question: str
    status: AnswerStatus
    points: list[AnswerPoint] = []
    # Statements by the AI that failed the checks and were removed.
    removed: int = 0
    note: str | None = None


class DifferenceKind(str, Enum):
    COMMON = "COMMON"
    CONTRADICTION = "CONTRADICTION"
    DIFFERENT_TIME = "DIFFERENT_TIME"
    DIFFERENT_EMPHASIS = "DIFFERENT_EMPHASIS"
    ONLY_A = "ONLY_A"
    ONLY_B = "ONLY_B"


class ComparisonRequest(BaseModel):
    url_a: str = Field(min_length=1, max_length=4000)
    url_b: str = Field(min_length=1, max_length=4000)


class ComparisonPoint(BaseModel):
    kind: DifferenceKind
    summary: str
    a: list[Reference] = []
    b: list[Reference] = []


class NamedEntity(BaseModel):
    name: str
    kind: str
    in_a: bool
    in_b: bool


class ComparisonStatus(str, Enum):
    COMPARED = "COMPARED"
    # At least one article could not be read, so its content was not compared.
    ARTICLE_UNAVAILABLE = "ARTICLE_UNAVAILABLE"
    SAME_TEXT = "SAME_TEXT"
    GEMINI_RATE_LIMITED = "GEMINI_RATE_LIMITED"
    GEMINI_UNAVAILABLE = "GEMINI_UNAVAILABLE"
    GEMINI_FAILED = "GEMINI_FAILED"
    INVALID_ANSWER = "INVALID_ANSWER"


class Comparison(BaseModel):
    id: str
    created_at: str
    title: str
    status: ComparisonStatus
    explanation: str
    same_event: bool | None = None
    a: SourceReport
    b: SourceReport
    points: list[ComparisonPoint] = []
    entities: list[NamedEntity] = []
    limitations: list[str] = []


class RadarItem(BaseModel):
    title: str
    publisher: str | None = None
    url: str
    publication_date: str | None = None


class Radar(BaseModel):
    items: list[RadarItem]
    fetched_at: str


class ShareLink(BaseModel):
    token: str
    expires_at: str


class JobStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


class JobStage(str, Enum):
    WAITING = "WAITING"
    READING_SUBMISSION = "READING_SUBMISSION"
    FINDING_CLAIMS = "FINDING_CLAIMS"
    SEARCHING = "SEARCHING"
    READING_ARTICLES = "READING_ARTICLES"
    ASSESSING = "ASSESSING"


class Job(BaseModel):
    """An investigation that runs in the background."""

    id: str
    created_at: str
    status: JobStatus
    stage: JobStage
    # The investigation, once the job is DONE.
    result_id: str | None = None
    error: str | None = None


class SharedComparison(BaseModel):
    """The public view of a comparison: everything but its id in the workspace."""

    created_at: str
    title: str
    status: ComparisonStatus
    explanation: str
    same_event: bool | None = None
    a: SourceReport
    b: SourceReport
    points: list[ComparisonPoint] = []
    entities: list[NamedEntity] = []
    limitations: list[str] = []


class SharedReport(BaseModel):
    """The public view: no conversation, and nothing about the workspace."""

    created_at: str
    title: str
    submission: Submission
    report: InvestigationReport
    timeline: Timeline
