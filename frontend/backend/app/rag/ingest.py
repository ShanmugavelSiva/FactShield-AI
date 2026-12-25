"""Resolve, fetch and extract one article, and record exactly how far that got."""

from __future__ import annotations

import hashlib
import math
import threading
from datetime import datetime, timezone

from app.rag.config import IngestLimits
from app.rag.extractor import METHOD, decode_html, extract
from app.rag.http_client import FetchError, SafeClient, host_of
from app.rag.models import RESTRICTED, Article, ExtractionStatus, FailureReason
from app.rag.resolver import LinkResolver
from app.rag.store import EvidenceStore


class IngestBusy(Exception):
    """Too many articles are being fetched already."""


class ArticleIngestor:
    def __init__(
        self, client: SafeClient | None = None, resolver: LinkResolver | None = None,
        limits: IngestLimits = IngestLimits(), store: EvidenceStore | None = None,
    ):
        self._client = client or SafeClient()
        self._resolver = resolver or LinkResolver(self._client, limits)
        self._limits = limits
        self.store = store or EvidenceStore(limits=limits)
        self._slots = threading.BoundedSemaphore(limits.max_concurrent)

    def ingest(self, url: str, headline: str | None = None, publisher: str | None = None) -> Article:
        """Never raises for a bad page: the returned record says what failed.

        `headline` and `publisher` come from the news feed and are used only when the page
        does not provide them.
        """
        url = url.strip()
        cached = self.store.find_full_text(url)
        if cached:
            return cached.model_copy(update={"original_url": url})
        if not self._slots.acquire(timeout=5):
            raise IngestBusy
        try:
            article = self._ingest(url, headline, publisher)
        finally:
            self._slots.release()
        article = article.model_copy(update={"duplicate_of": self.store.find_duplicate(article)})
        self.store.save(article)
        return article

    @staticmethod
    def headline_only(url: str, headline: str | None, publisher: str | None, reason: FailureReason) -> Article:
        """Describe an article that was not fetched."""
        return _incomplete({
            "original_url": url, "title": headline or None, "publisher": publisher or None,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }, reason)

    def _ingest(self, url: str, headline: str | None, publisher: str | None) -> Article:
        record = {
            "original_url": url, "title": headline or None, "publisher": publisher or None,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            target = self._resolver.resolve(url)
            record["final_url"] = target
            cached = self.store.find_full_text(target)
            if cached:
                return cached.model_copy(update={"original_url": url})
            page = self._client.get(target)
        except FetchError as error:
            return _incomplete(
                record, error.reason, http_status=error.status,
                retry_after_seconds=math.ceil(error.retry_after) if error.retry_after else None,
            )
        record["fetched_at"] = datetime.now(timezone.utc).isoformat()
        html = decode_html(page.body, page.headers.get("content-type", ""))
        found = extract(html, page.url)
        record |= {"final_url": page.url, "http_status": page.status}
        if found.bot_check:
            # Nothing on this page belongs to the article, including its title.
            return _incomplete(record, FailureReason.BOT_CHECK)
        record |= {
            "canonical_url": found.canonical_url,
            "publisher": found.publisher or publisher or host_of(page.url).removeprefix("www."),
            "title": found.title or headline or None,
            "author": found.author, "description": found.description, "publication_date": found.publication_date,
        }
        if found.paywalled:
            return _incomplete(record, FailureReason.PAYWALLED)
        if len(found.text or "") < self._limits.min_article_chars:
            return _incomplete(record, FailureReason.NO_ARTICLE_TEXT)
        return Article(
            **record, article_id=_article_id(found.canonical_url), article_text=found.text,
            extraction_status=ExtractionStatus.FULL_ARTICLE, extraction_method=METHOD,
            content_hash=hashlib.sha256(found.text.encode()).hexdigest(),
        )


def _article_id(url: str) -> str:
    """The same page always gets the same id; content_hash shows whether its text changed."""
    return "art_" + hashlib.sha256(url.encode()).hexdigest()[:20]


def _incomplete(record: dict, reason: FailureReason, **details) -> Article:
    if reason in RESTRICTED:
        status = ExtractionStatus.ACCESS_RESTRICTED
    elif reason is FailureReason.NOT_HTML:
        status = ExtractionStatus.UNSUPPORTED_FORMAT
    else:
        status = ExtractionStatus.HEADLINE_ONLY if record.get("title") else ExtractionStatus.EXTRACTION_FAILED
    url = record.get("canonical_url") or record.get("final_url") or record["original_url"]
    return Article(**(record | details), article_id=_article_id(url), extraction_status=status, failure_reason=reason)
