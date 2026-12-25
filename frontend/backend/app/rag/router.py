"""Article ingestion endpoints. Mounted only when FACTSHIELD_RAG_ENABLED is on."""

from __future__ import annotations

from functools import lru_cache
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException

from app.evidence.models import InvestigateRequest
from app.rag.assessment import GeminiError
from app.rag.config import data_dir
from app.rag.ingest import ArticleIngestor, IngestBusy
from app.rag.models import (
    Article, ArticleRequest, ArticleSummary, AssessmentStatus, FailureReason, InvestigationReport, SearchRequest,
    SearchResponse,
)
from app.rag.retriever import HybridRetriever
from app.rag.service import Investigator
from app.rag.store import EvidenceStore

PREVIEW_CHARS = 300
router = APIRouter(prefix="/evidence/v2", tags=["evidence-v2"])


_providers: dict[str, Callable] = {}


def connect(search_news: Callable[[str, int], dict], generate_json: Callable[[str], object]) -> None:
    """Reuse the news search and the Gemini configuration that Phase 1 already has."""
    _providers.update(search_news=search_news, generate_json=generate_json)


def _ask_gemini(prompt: str) -> object:
    """Keep rate limits and outages apart, which the Phase 1 adapter reports as one error."""
    try:
        return _providers["generate_json"](prompt)
    except HTTPException as error:
        if error.status_code == 503:  # no API key
            raise
        code = getattr(error.__cause__, "code", None)
        status = {
            429: AssessmentStatus.GEMINI_RATE_LIMITED, 500: AssessmentStatus.GEMINI_UNAVAILABLE,
            503: AssessmentStatus.GEMINI_UNAVAILABLE, 504: AssessmentStatus.GEMINI_UNAVAILABLE,
        }.get(code, AssessmentStatus.GEMINI_FAILED)
        raise GeminiError(status) from error


@lru_cache(maxsize=1)
def get_ingestor() -> ArticleIngestor:
    return ArticleIngestor(store=EvidenceStore(data_dir() / "evidence.db"))


@lru_cache(maxsize=1)
def get_retriever() -> HybridRetriever:
    return HybridRetriever.from_environment(get_ingestor().store)


def get_investigator(
    ingestor: ArticleIngestor = Depends(get_ingestor), retriever: HybridRetriever = Depends(get_retriever)
) -> Investigator:
    return Investigator(_providers["search_news"], _ask_gemini, ingestor, retriever)


def _summary(article: Article, passages: int) -> ArticleSummary:
    text = article.article_text or ""
    return ArticleSummary(
        **article.model_dump(exclude={"article_text"}),
        text_length=len(text), passages=passages, text_preview=text[:PREVIEW_CHARS] or None,
    )


@router.post("/articles", response_model=ArticleSummary)
def ingest_article(
    request: ArticleRequest,
    ingestor: ArticleIngestor = Depends(get_ingestor),
    retriever: HybridRetriever = Depends(get_retriever),
):
    """Fetch and index one public article. An unreadable page is a labelled result, not an error."""
    try:
        article = ingestor.ingest(request.url)
    except IngestBusy as error:
        raise HTTPException(
            status_code=503, detail="Too many articles are being fetched. Try again shortly.",
            headers={"Retry-After": "10"},
        ) from error
    # One message for both, so the reply does not reveal which internal names exist.
    if article.failure_reason in {FailureReason.INVALID_URL, FailureReason.UNSAFE_URL, FailureReason.DNS_FAILED}:
        raise HTTPException(status_code=422, detail="The URL is not a reachable public web page.")
    return _summary(article, retriever.index(article))


@router.get("/articles/{article_id}", response_model=ArticleSummary)
def article_status(article_id: str, ingestor: ArticleIngestor = Depends(get_ingestor)):
    article = ingestor.store.get(article_id)
    if article is None:
        raise HTTPException(status_code=404, detail="Article not found or expired.")
    return _summary(article, ingestor.store.passage_count(article_id))


@router.post("/search", response_model=SearchResponse)
def search_passages(request: SearchRequest, retriever: HybridRetriever = Depends(get_retriever)):
    """Search the passages of ingested articles by keyword and by meaning."""
    return retriever.search(
        request.query, limit=request.limit, article_ids=request.article_ids, publisher=request.publisher
    )


@router.post("/investigate", response_model=InvestigationReport)
def investigate_with_articles(request: InvestigateRequest, investigator: Investigator = Depends(get_investigator)):
    """Check each claim against numbered sentences from the articles that could be read."""
    try:
        return investigator.investigate(request.text)
    except GeminiError as error:
        # Without extracted claims there is nothing to report, and no verdict is invented.
        busy = error.status is not AssessmentStatus.GEMINI_FAILED
        raise HTTPException(
            status_code=503 if busy else 502, detail=f"{error} No claim was checked.",
            headers={"Retry-After": "60"} if busy else None,
        ) from error
