"""Investigate a submission: find articles, read them, retrieve passages and assess each claim."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from itertools import zip_longest
from typing import Callable

from app.evidence.assessment import overall_verdict
from app.evidence.claims import extract_claims, normalize_for_match, split_sentences
from app.evidence.models import ExtractedClaim, SearchStatus, Verdict
from app.evidence.service import SEARCH_WORKERS, _search_status, _unretrieved_explanation, parse_published_at
from app.rag.assessment import GeminiError, judge, number_sentences, request_assessments
from app.rag.chunker import chunk_article
from app.rag.config import InvestigationLimits
from app.rag.ingest import ArticleIngestor, IngestBusy
from app.rag.models import (
    Article, AssessmentStatus, ClaimReport, ComponentStatus, ExtractionStatus, FailureReason,
    InvestigationReport, JobStage, SourceReport,
)
from app.rag.ranking import is_near_copy, select_passages
from app.rag.retriever import HybridRetriever


class Investigator:
    def __init__(
        self, search_news: Callable[[str, int], dict], generate_json: Callable[[str], object],
        ingestor: ArticleIngestor, retriever: HybridRetriever, limits: InvestigationLimits = InvestigationLimits(),
        clock: Callable[[], float] = time.monotonic,
    ):
        self._search_news, self._generate, self._ingestor = search_news, generate_json, ingestor
        self._retriever, self._limits, self._clock = retriever, limits, clock

    def investigate(
        self, text: str, own_article: Article | None = None, progress: Callable[[JobStage], None] = lambda stage: None,
    ) -> InvestigationReport:
        """Raises GeminiError only if the claims cannot be extracted.

        `own_article` is the article the text came from. It cannot confirm itself.
        `progress` is called before each step.
        """
        progress(JobStage.FINDING_CLAIMS)
        skipped: list[str] = []
        extracted = extract_claims(text, self._generate, skipped)
        claims = {f"C{number}": claim for number, claim in enumerate(extracted, start=1)}
        progress(JobStage.SEARCHING)
        with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as pool:
            found = dict(zip(claims, pool.map(
                lambda claim: self._search_news(claim.text, self._limits.results_per_claim), claims.values()
            )))
        progress(JobStage.READING_ARTICLES)
        sources, articles = self._read_articles(list(found.values()), text, own_article)
        readable = [item.article_id for item in articles.values() if item.extraction_status is ExtractionStatus.FULL_ARTICLE]
        semantic: ComponentStatus | None = None
        rankings = []
        if readable:
            semantic = ComponentStatus.OK
            self._retriever.index_all([articles[article_id] for article_id in readable])
            for claim in claims.values():
                result = self._retriever.search(claim.text, self._limits.passages_per_claim * 2, readable)
                rankings.append([item.chunk for item in select_passages(result.results, self._limits.passages_per_claim)])
                if result.semantic_search is not ComponentStatus.OK:
                    semantic = result.semantic_search
        # Take passages in turn, so that every claim gets its best ones before the text limit.
        chunks = [chunk for row in zip_longest(*rankings) for chunk in row if chunk]
        # Keyword search cannot match a claim with an article in another language. The news search
        # did find that article for the claim, so at least its opening passage is assessed.
        found_in = {chunk.article_id for chunk in chunks}
        chunks += [chunk for article_id in readable if article_id not in found_in for chunk in chunk_article(articles[article_id])[:1]]
        numbered = number_sentences(sources, articles, chunks, self._limits.max_evidence_chars)

        failure: AssessmentStatus | None = None
        message = ""
        answers: dict[str, dict] = {}
        if numbered:
            progress(JobStage.ASSESSING)
            try:
                raw = request_assessments(claims, sources, numbered, self._generate)
                if raw is None:
                    failure, message = AssessmentStatus.INVALID_ANSWER, "The AI returned an unusable answer."
                else:
                    answers = raw
            except GeminiError as error:
                failure, message = error.status, str(error)
        by_id = {source.source_id: source for source in sources}
        reports = [
            self._report(key, claim, found[key], failure, message, answers.get(key), numbered, by_id)
            for key, claim in claims.items()
        ]
        verdict, explanation = _overall(reports)
        return InvestigationReport(
            verdict=verdict, explanation=explanation, claims=reports, sources=sources, semantic_search=semantic, skipped_claims=skipped,
            checked_at=datetime.now(timezone.utc).isoformat(),
        )

    def _read_articles(
        self, results: list[dict], text: str, own_article: Article | None
    ) -> tuple[list[SourceReport], dict[str, Article]]:
        """Read the found articles, taking results from each claim in turn."""
        items: dict[str, dict] = {}
        for row in zip_longest(*(result["sources"] for result in results)):
            for item in filter(None, row):
                items.setdefault(item["url"], item)
        chosen = list(items.values())[:self._limits.max_articles]
        deadline = self._clock() + self._limits.article_seconds

        def read(item: dict) -> Article:
            details = (item["url"], item["title"].removesuffix(f" - {item['source']}"), item["source"])
            if self._clock() >= deadline:
                return self._ingestor.headline_only(*details, FailureReason.TIME_LIMIT)
            try:
                return self._ingestor.ingest(*details)
            except IngestBusy:
                return self._ingestor.headline_only(*details, FailureReason.HOST_BUSY)

        with ThreadPoolExecutor(max_workers=2) as pool:
            read_articles = list(pool.map(read, chosen))
        sources: list[SourceReport] = []
        articles: dict[str, Article] = {}
        hashes: set[str] = set()
        for item, article in zip(chosen, read_articles):
            if _is_own_article(article, own_article) or _is_same_text(text, article.article_text):
                continue
            # A second link to the same page, or a copy of the same text, is not another source.
            if article.article_id in articles or (article.content_hash and article.content_hash in hashes):
                continue
            hashes |= {article.content_hash} if article.content_hash else set()
            original = next((source for source in sources if _repeats(article, articles[source.article_id])), None)
            articles[article.article_id] = article
            feed_date = parse_published_at(item.get("published_at"))
            sources.append(SourceReport(
                source_id=f"S{len(sources) + 1}", article_id=article.article_id, title=article.title,
                publisher=article.publisher, url=article.canonical_url or article.final_url or article.original_url,
                publication_date=article.publication_date or feed_date,
                date_from="page" if article.publication_date else "feed" if feed_date else None,
                extraction_status=article.extraction_status, failure_reason=article.failure_reason,
                content_hash=article.content_hash,
                same_text_as=(original.same_text_as or original.source_id) if original else None,
            ))
        return sources, articles

    @staticmethod
    def _report(key, claim: ExtractedClaim, search, failure, message, answer, numbered, sources) -> ClaimReport:
        report = ClaimReport(
            id=key, text=claim.text, excerpt=claim.excerpt, assessment_status=AssessmentStatus.NO_EVIDENCE,
            explanation="", search_status=_search_status(search), search_queries=search["queries_tried"],
        )
        if not numbered:
            report.verdict = Verdict.UNVERIFIED
            report.explanation = (
                "News results were found, but none could be used: they could not be read or were copies of the submitted article." if report.search_status is SearchStatus.RESULTS_FOUND
                else _unretrieved_explanation(report.search_status)
            )
            return report
        if failure is None and answer is None:
            failure, message = AssessmentStatus.INVALID_ANSWER, "The AI did not assess this claim."
        if failure is not None:
            report.assessment_status = failure
            report.explanation = f"{message} This claim has no verdict. The sources found are listed."
            return report
        report.assessment_status = AssessmentStatus.ASSESSED
        (
            report.verdict, report.explanation, report.evidence, report.conflicting_evidence, report.limitations,
            report.publishers, report.publisher_check,
        ) = judge(answer, numbered, sources, claim.text)
        if not report.evidence and report.search_status is not SearchStatus.RESULTS_FOUND:
            report.explanation = _unretrieved_explanation(report.search_status)
        return report


def _is_own_article(article: Article, own: Article | None) -> bool:
    if own is None:
        return False
    # The same story, found through a link that could not be opened, has only its headline.
    same_headline = article.article_text is None and normalize_for_match(article.title) == normalize_for_match(own.title)
    return article.article_id == own.article_id or bool(article.title) and same_headline


def _repeats(article: Article, other: Article) -> bool:
    """True if the second report is not a separate one: the same agency text, or the same headline."""
    if article.article_text and other.article_text:
        return is_near_copy(article.article_text, other.article_text)
    # Without both texts only the headline can be compared.
    return bool(article.title) and normalize_for_match(article.title) == normalize_for_match(other.title)


def _is_same_text(submission: str, article_text: str | None) -> bool:
    """True if a submitted article is this article or a copy of it, which proves nothing about it."""
    sentences = [normalize_for_match(item) for item in split_sentences(submission)]
    sentences = [item for item in sentences if len(item.split()) >= 6]
    if len(sentences) < 3 or not article_text:
        return False
    flat = normalize_for_match(article_text)
    return sum(item in flat for item in sentences) >= 0.6 * len(sentences)


def _overall(reports: list[ClaimReport]) -> tuple[Verdict | None, str]:
    missing = [report for report in reports if report.verdict is None]
    if missing:
        return None, f"No overall verdict: {len(missing)} of {len(reports)} claims could not be assessed. {missing[0].explanation}"
    return overall_verdict([report.verdict for report in reports])
