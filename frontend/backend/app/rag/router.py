"""Phase 2 endpoints. Mounted only when FACTSHIELD_RAG_ENABLED is on.

Everything except shared reports needs a workspace key, and shows only that workspace's records.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from functools import lru_cache
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.database import shared_database
from app.limits import limit
from app.rag.assessment import GeminiError
from app.rag.cases import CaseStore, ConversationFull, new_id
from app.rag.compare import compare_articles
from app.rag.config import data_dir, radar_enabled
from app.rag.followup import UnusableAnswer, answer_question, collect_records, suggest_questions
from app.rag.ingest import ArticleIngestor, IngestBusy
from app.rag.jobs import JobProgress, JobRunner, JobStore, QueueFull
from app.rag.models import (
    Article, ArticleRequest, ArticleSummary, AssessmentStatus, CaseSummary, Comparison, ComparisonRequest, Exchange,
    ExtractionStatus, FailureReason, InvestigationReport, InvestigationRequest, Job, JobStage, MlSignal, QuestionRequest, Radar, Reference, ReferenceKind,
    SavedInvestigation, SearchRequest, SearchResponse, SharedComparison, SharedReport, ShareLink, Submission,
)
from app.rag.report import comparison_to_markdown, to_markdown
from app.rag.retriever import HybridRetriever
from app.rag.service import Investigator
from app.rag.store import EvidenceStore
from app.rag.timeline import build_timeline
from app.verify import NotAssessed, Verification, from_articles
from app.workspace import require_workspace

PREVIEW_CHARS = 300
MAX_CLAIM_TEXT = 8000
router = APIRouter(prefix="/evidence/v2", tags=["evidence-v2"])
_NOT_FOUND = "This investigation does not exist in your workspace."
_NO_COMPARISON = "This comparison does not exist in your workspace."
_BAD_URL = {FailureReason.INVALID_URL, FailureReason.UNSAFE_URL, FailureReason.DNS_FAILED}
# Each investigation holds several articles in memory, so only a few run at the same time.
_running = threading.BoundedSemaphore(2)

_providers: dict[str, Callable] = {}


def connect(
    search_news: Callable[[str, int], dict], generate_json: Callable[[str], object],
    predict: Callable[[str], dict] | None = None, fact_checks: Callable[[], list[dict]] | None = None,
) -> None:
    """Reuse the news search, Gemini configuration and classifier that the main app already has."""
    _providers.update(search_news=search_news, generate_json=generate_json, predict=predict, fact_checks=fact_checks)


def _ask_gemini(prompt: str) -> object:
    """Keep rate limits and outages apart, which the Phase 1 adapter reports as one error."""
    try:
        return _providers["generate_json"](prompt)
    except HTTPException as error:
        if error.status_code == 503:  # no API key
            raise
        code = 504 if error.status_code == 504 else getattr(error.__cause__, "code", None)
        status = {
            429: AssessmentStatus.GEMINI_RATE_LIMITED, 500: AssessmentStatus.GEMINI_UNAVAILABLE,
            503: AssessmentStatus.GEMINI_UNAVAILABLE, 504: AssessmentStatus.GEMINI_UNAVAILABLE,
        }.get(code, AssessmentStatus.GEMINI_FAILED)
        raise GeminiError(status) from error


def _gemini_http_error(error: GeminiError, nothing_done: str) -> HTTPException:
    busy = error.status is not AssessmentStatus.GEMINI_FAILED
    return HTTPException(
        status_code=503 if busy else 502, detail=f"{error} {nothing_done}", headers={"Retry-After": "60"} if busy else None
    )


@lru_cache(maxsize=1)
def get_ingestor() -> ArticleIngestor:
    return ArticleIngestor(store=EvidenceStore(data_dir() / "evidence.db"))


@lru_cache(maxsize=1)
def get_retriever() -> HybridRetriever:
    return HybridRetriever.from_environment(get_ingestor().store)


@lru_cache(maxsize=1)
def get_cases() -> CaseStore:
    return CaseStore(shared_database() or data_dir() / "cases.db")


def get_investigator(
    ingestor: ArticleIngestor = Depends(get_ingestor), retriever: HybridRetriever = Depends(get_retriever)
) -> Investigator:
    return Investigator(_providers["search_news"], _ask_gemini, ingestor, retriever)


# Articles


def _summary(article: Article, passages: int) -> ArticleSummary:
    text = article.article_text or ""
    return ArticleSummary(
        **article.model_dump(exclude={"article_text"}),
        text_length=len(text), passages=passages, text_preview=text[:PREVIEW_CHARS] or None,
    )


def _ingest(ingestor: ArticleIngestor, url: str) -> Article:
    try:
        article = ingestor.ingest(url)
    except IngestBusy as error:
        raise HTTPException(
            status_code=503, detail="Too many articles are being fetched. Try again shortly.",
            headers={"Retry-After": "10"},
        ) from error
    # One message for all, so the reply does not reveal which internal names exist.
    if article.failure_reason in _BAD_URL:
        raise HTTPException(status_code=422, detail="The URL is not a reachable public web page.")
    return article


@router.post(
    "/articles", response_model=ArticleSummary, dependencies=[Depends(require_workspace), Depends(limit("article", 40, 300))]
)
def ingest_article(
    request: ArticleRequest, ingestor: ArticleIngestor = Depends(get_ingestor),
    retriever: HybridRetriever = Depends(get_retriever),
):
    """Fetch and index one public article. An unreadable page is a labelled result, not an error."""
    article = _ingest(ingestor, request.url)
    return _summary(article, retriever.index(article))


@router.get("/articles/{article_id}", response_model=ArticleSummary, dependencies=[Depends(require_workspace)])
def article_status(article_id: str, ingestor: ArticleIngestor = Depends(get_ingestor)):
    article = ingestor.store.get(article_id)
    if article is None:
        raise HTTPException(status_code=404, detail="Article not found or expired.")
    return _summary(article, ingestor.store.passage_count(article_id))


@router.post(
    "/search", response_model=SearchResponse, dependencies=[Depends(require_workspace), Depends(limit("search", 120, 1000))]
)
def search_passages(request: SearchRequest, retriever: HybridRetriever = Depends(get_retriever)):
    """Search the passages of the named articles by keyword and by meaning."""
    if not request.article_ids:
        # The article store is shared, so an open search would show what others have looked up.
        raise HTTPException(status_code=422, detail="Name the articles to search in article_ids.")
    return retriever.search(
        request.query, limit=request.limit, article_ids=request.article_ids, publisher=request.publisher
    )


# Investigations


def _ml_signal(text: str) -> MlSignal | None:
    """Runs after the verdict and is only shown next to it. Its failure changes nothing."""
    try:
        result = _providers["predict"](text)
        return MlSignal(**{key: result[key] for key in ("prediction", "confidence", "explanation")})
    except Exception as error:
        print(f"ML signal unavailable: {type(error).__name__}")
        return None


@router.post("/investigate", response_model=SavedInvestigation, dependencies=[Depends(limit("investigate", 20, 100))])
def investigate_with_articles(
    request: InvestigationRequest, owner: str = Depends(require_workspace),
    investigator: Investigator = Depends(get_investigator), ingestor: ArticleIngestor = Depends(get_ingestor),
    cases: CaseStore = Depends(get_cases),
):
    """Check each claim against numbered sentences from the articles that could be read, and save the result."""
    if not _running.acquire(blocking=False):
        raise HTTPException(
            status_code=503, detail="Other investigations are running. Try again in a minute.", headers={"Retry-After": "60"}
        )
    try:
        case = _run_investigation(request, investigator, ingestor)
    finally:
        _running.release()
    cases.save(owner, case)
    return case


def verify_with_articles(claim: str) -> Verification:
    """The same pipeline for POST /verify. The result is not saved as an investigation."""
    if not _running.acquire(blocking=False):
        raise HTTPException(
            status_code=503, detail="Other investigations are running. Try again in a minute.", headers={"Retry-After": "60"}
        )
    try:
        return from_articles(claim, get_investigator(get_ingestor(), get_retriever()).investigate(claim))
    except GeminiError as error:
        raise _gemini_http_error(error, "No claim was checked.") from error
    except NotAssessed as error:
        raise HTTPException(status_code=502, detail=f"The claim was not assessed. {error}") from error
    finally:
        _running.release()


def _run_investigation(
    request: InvestigationRequest, investigator: Investigator, ingestor: ArticleIngestor,
    progress: Callable[[JobStage], None] = lambda stage: None,
) -> SavedInvestigation:
    if request.url:
        progress(JobStage.READING_SUBMISSION)
    article = _ingest(ingestor, request.url) if request.url else None
    if article and article.extraction_status is not ExtractionStatus.FULL_ARTICLE:
        raise HTTPException(status_code=422, detail=_unreadable(article))
    full_text = "\n".join(filter(None, [article.title, article.article_text])) if article else request.text
    text = full_text[:MAX_CLAIM_TEXT]
    try:
        report = investigator.investigate(text, article, progress)
    except GeminiError as error:
        # Without extracted claims there is nothing to report, and no verdict is invented.
        raise _gemini_http_error(error, "No claim was checked.") from error
    title = (article.title if article else None) or " ".join(text.split())
    case = SavedInvestigation(
        id=new_id("inv"), created_at=datetime.now(timezone.utc).isoformat(),
        title=title if len(title) <= 140 else title[:139].rstrip() + "…",
        submission=Submission(
            kind="url" if article else "text", text=text, shortened=len(full_text) > len(text),
            url=(article.canonical_url or article.original_url) if article else None,
            title=article.title if article else None, publisher=article.publisher if article else None,
            publication_date=article.publication_date if article else None,
        ),
        report=report, ml_signal=_ml_signal(full_text),
        timeline=build_timeline(report.sources, [item for claim in report.claims for item in claim.evidence]),
    )
    case.suggested_questions = suggest_questions(case)
    return case


@lru_cache(maxsize=1)
def get_runner() -> JobRunner:
    def investigate(request: InvestigationRequest, progress: JobProgress) -> SavedInvestigation:
        ingestor = get_ingestor()
        # The same as in the direct endpoint, but each Gemini request is recorded with the job.
        investigator = Investigator(
            _providers["search_news"], lambda prompt: progress.ask(prompt, _ask_gemini), ingestor, get_retriever()
        )
        return _run_investigation(request, investigator, ingestor, progress)

    return JobRunner(JobStore(get_cases()), investigate, _running)


@router.post("/jobs", response_model=Job, status_code=202, dependencies=[Depends(limit("investigate", 20, 100))])
def start_job(request: InvestigationRequest, owner: str = Depends(require_workspace), runner: JobRunner = Depends(get_runner)):
    """Start the same investigation in the background. The reply comes at once, and the job survives a restart."""
    try:
        return runner.submit(owner, request)
    except QueueFull as error:
        raise HTTPException(
            status_code=429 if error.own else 503,
            detail="Your earlier investigations are still running. Please wait for them." if error.own
            else "Many investigations are waiting. Try again in a few minutes.", headers={"Retry-After": "120"},
        ) from error


@router.get("/jobs/{job_id}", response_model=Job)
def get_job(job_id: str, owner: str = Depends(require_workspace), runner: JobRunner = Depends(get_runner)):
    """How far a job is. When it is DONE, result_id names the investigation. Kept for a day."""
    job = runner.jobs.get(owner, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="This job does not exist in your workspace, or it ended long ago.")
    return job


def _unreadable(article: Article) -> str:
    reason = {
        ExtractionStatus.ACCESS_RESTRICTED: "The publisher does not allow this page to be read automatically.",
        ExtractionStatus.UNSUPPORTED_FORMAT: "This link is not a web article.",
    }.get(article.extraction_status, "No article text could be read from this page.")
    return f"{reason} Paste the text of the article instead."


def _investigation(cases: CaseStore, owner: str, case_id: str) -> SavedInvestigation:
    case = cases.investigation(owner, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return case


@router.get("/investigations", response_model=list[CaseSummary])
def list_cases(
    limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0), owner: str = Depends(require_workspace),
    cases: CaseStore = Depends(get_cases),
):
    """This workspace's investigations and comparisons, newest first."""
    return cases.list(owner, limit, offset)


@router.get("/investigations/{case_id}", response_model=SavedInvestigation)
def get_investigation(case_id: str, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases)):
    return _investigation(cases, owner, case_id)


@router.delete("/investigations/{case_id}", status_code=204)
def delete_case(case_id: str, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases)):
    """Delete an investigation or comparison, with its conversation and share link."""
    if not cases.delete(owner, case_id):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)


@router.get("/investigations/{case_id}/report", response_class=Response)
def download_report(case_id: str, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases)):
    """The investigation as a Markdown file."""
    return _markdown_file(to_markdown(_investigation(cases, owner, case_id)), "factshield-report.md")


def _markdown_file(text: str, name: str) -> Response:
    return Response(
        text, media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff"},
    )


# Interactive Evidence AI


def _articles(case: SavedInvestigation, store: EvidenceStore) -> dict[str, Article]:
    """The cached articles, if their text is still the one that was assessed."""
    found = {}
    for source in case.report.sources:
        article = store.get(source.article_id) if source.content_hash else None
        if article and article.content_hash == source.content_hash:
            found[source.article_id] = article
    return found


@router.get(
    "/investigations/{case_id}/evidence", response_model=list[Reference], dependencies=[Depends(limit("search", 120, 1000))]
)
def find_evidence(
    case_id: str, query: str = Query(min_length=1, max_length=500), owner: str = Depends(require_workspace),
    cases: CaseStore = Depends(get_cases), ingestor: ArticleIngestor = Depends(get_ingestor),
    retriever: HybridRetriever = Depends(get_retriever),
):
    """The publisher sentences a question would be answered from. Uses no AI model quota."""
    case = _investigation(cases, owner, case_id)
    records = collect_records(query, case, _articles(case, ingestor.store), retriever)
    return [item for item in records.values() if item.kind in {ReferenceKind.ARTICLE_SENTENCE, ReferenceKind.HEADLINE}]


@router.get("/investigations/{case_id}/messages", response_model=list[Exchange])
def conversation(case_id: str, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases)):
    _investigation(cases, owner, case_id)
    return cases.exchanges(owner, case_id)


@router.post(
    "/investigations/{case_id}/messages", response_model=Exchange, dependencies=[Depends(limit("question", 60, 300))]
)
def ask(
    case_id: str, request: QuestionRequest, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases),
    ingestor: ArticleIngestor = Depends(get_ingestor), retriever: HybridRetriever = Depends(get_retriever),
):
    """Answer a question from this investigation's evidence only."""
    case = _investigation(cases, owner, case_id)
    full = HTTPException(status_code=409, detail="This investigation has reached its question limit.")
    history = cases.exchanges(owner, case_id)
    if len(history) >= cases.limits.max_questions:
        raise full
    try:
        exchange = answer_question(
            request.question, case, history, _articles(case, ingestor.store), retriever, _ask_gemini
        )
        if not cases.add_exchange(owner, case_id, exchange):
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
    except GeminiError as error:
        raise _gemini_http_error(error, "Your question was not answered.") from error
    except UnusableAnswer as error:
        raise HTTPException(status_code=502, detail="The AI returned an unusable answer. Please ask again.") from error
    except ConversationFull as error:
        raise full from error
    return exchange


# Comparison


@router.post("/comparisons", response_model=Comparison, dependencies=[Depends(limit("compare", 20, 100))])
def compare(
    request: ComparisonRequest, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases),
    ingestor: ArticleIngestor = Depends(get_ingestor),
):
    """Compare two articles sentence by sentence and save the result."""
    result = compare_articles(_ingest(ingestor, request.url_a), _ingest(ingestor, request.url_b), _ask_gemini)
    cases.save(owner, result)
    return result


@router.get("/comparisons/{case_id}", response_model=Comparison)
def get_comparison(case_id: str, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases)):
    result = cases.comparison(owner, case_id)
    if result is None:
        raise HTTPException(status_code=404, detail=_NO_COMPARISON)
    return result


@router.get("/comparisons/{case_id}/report", response_class=Response)
def download_comparison(case_id: str, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases)):
    """The comparison as a Markdown file."""
    return _markdown_file(comparison_to_markdown(get_comparison(case_id, owner, cases)), "factshield-comparison.md")


# Latest fact-checks (optional)

_radar: tuple[float, Radar] | None = None
_radar_lock = threading.Lock()
RADAR_SECONDS = 1800


@router.get("/radar", response_model=Radar, dependencies=[Depends(limit("radar", 60, 2000))])
def radar():
    """Recent fact-check headlines, fetched at most every 30 minutes for all visitors together."""
    global _radar
    if not radar_enabled():
        raise HTTPException(status_code=404, detail="This feature is off.")
    with _radar_lock:
        if _radar is None or time.monotonic() - _radar[0] > RADAR_SECONDS:
            try:
                items = _providers["fact_checks"]()
            except Exception as error:
                print(f"Fact-check feed unavailable: {type(error).__name__}")
                raise HTTPException(status_code=503, detail="The news feed is unavailable right now.") from error
            _radar = (time.monotonic(), Radar(items=items, fetched_at=datetime.now(timezone.utc).isoformat()))
        return _radar[1]


# Sharing


@router.post("/investigations/{case_id}/share", response_model=ShareLink)
def share(case_id: str, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases)):
    """Create a public link. It replaces an earlier one and expires by itself."""
    link = cases.share(owner, case_id)
    if link is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return link


@router.delete("/investigations/{case_id}/share", status_code=204)
def stop_sharing(case_id: str, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases)):
    _investigation(cases, owner, case_id)
    cases.unshare(owner, case_id)


@router.get("/shared/{token}", response_model=SharedReport, dependencies=[Depends(limit("shared", 200, 5000))])
def shared_report(token: str, response: Response, cases: CaseStore = Depends(get_cases)):
    """A report that its owner chose to share. Only this endpoint and the next need no workspace."""
    case = cases.shared(token)
    if case is None:
        raise HTTPException(status_code=404, detail="This link does not exist or has expired.")
    response.headers["X-Robots-Tag"] = "noindex"
    response.headers["Cache-Control"] = "no-store"
    return SharedReport(**case.model_dump(include=set(SharedReport.model_fields)))


@router.post("/comparisons/{case_id}/share", response_model=ShareLink)
def share_comparison(case_id: str, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases)):
    """Create a public link to a comparison. It replaces an earlier one and expires by itself."""
    link = cases.share(owner, case_id, "comparison")
    if link is None:
        raise HTTPException(status_code=404, detail=_NO_COMPARISON)
    return link


@router.delete("/comparisons/{case_id}/share", status_code=204)
def stop_sharing_comparison(case_id: str, owner: str = Depends(require_workspace), cases: CaseStore = Depends(get_cases)):
    get_comparison(case_id, owner, cases)
    cases.unshare(owner, case_id)


@router.get(
    "/shared/comparisons/{token}", response_model=SharedComparison, dependencies=[Depends(limit("shared", 200, 5000))]
)
def shared_comparison(token: str, response: Response, cases: CaseStore = Depends(get_cases)):
    result = cases.shared_comparison(token)
    if result is None:
        raise HTTPException(status_code=404, detail="This link does not exist or has expired.")
    response.headers["X-Robots-Tag"] = "noindex"
    response.headers["Cache-Control"] = "no-store"
    return SharedComparison(**result.model_dump(exclude={"id"}))
