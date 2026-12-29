"""Check three known claims against the real internet, within a small fixed budget.

    cd frontend/backend
    venv/bin/python evaluation/live_check.py            # the first three claims
    venv/bin/python evaluation/live_check.py second     # Tamil, and one that no report should settle

At most 6 Gemini requests and 20 other web requests, one at a time and never repeated. The run stops
at the first 429 or 503 from any server. Without GEMINI_API_KEY only the search, the
article reading and the passage selection are checked, and no verdict is recorded.

Each run writes one new folder under app/data/phase2_m5_eval. Nothing is overwritten.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.pop("DATABASE_URL", None)  # never touch a real database

from app import main  # noqa: E402
from app.rag import router  # noqa: E402
from app.rag.config import IngestLimits, InvestigationLimits  # noqa: E402
from app.rag.http_client import FetchError, SafeClient, host_of, pinned_transport  # noqa: E402
from app.rag.ingest import ArticleIngestor  # noqa: E402
from app.rag.models import FailureReason  # noqa: E402
from app.rag.retriever import HybridRetriever  # noqa: E402
from app.rag.service import Investigator  # noqa: E402
from app.rag.store import EvidenceStore  # noqa: E402

GEMINI_LIMIT = 6
WEB_LIMIT = 20
FEEDS_PER_CLAIM = 2
# Google News link (2 or 3 requests), robots.txt, and the page.
ARTICLE_COST = 5
GOOGLE_NEWS = "news.google.com"
# Claims from the Phase 1 evaluation, with the verdict recorded there. A recorded verdict is a
# comparison, not the truth: E2 is included because the evidence did not settle it.
CLAIMS = [
    ("E1", "known supported", "NASA launched the Artemis II mission around the Moon in 2026.", "SUPPORTED", "phase1_eval_v2/E1.json"),
    ("E4", "known refuted", "5G mobile networks cause COVID-19.", "REFUTED", "phase1_eval_v4/E4-attempt2.json"),
    ("E2", "ambiguous", "The US Federal Reserve raised interest rates in December 2026.", "UNVERIFIED", "phase1_eval_v2/E2.json"),
]
# A claim with conflicting reports is missing here: which claims have them is only known after a search.
SECOND_CLAIMS = [
    ("T1", "Tamil, known supported", "சந்திரயான்-3 நிலவின் தென் துருவம் அருகே தரையிறங்கியது.", "SUPPORTED", "phase1_eval_v2/T1.json"),
    ("T5", "Tamil, known refuted", "சந்திரயான்-3 இரண்டு விண்வெளி வீரர்களுடன் நிலவில் தரையிறங்கியது.", "REFUTED", "phase1_eval_v2/T5.json"),
    ("E9", "invented local detail, should stay unverified", "The public library in Karur bought 312 new chairs in November 2026.", "UNVERIFIED", "phase1_eval_v2/E9.json"),
]


class Stopped(Exception):
    """The budget is used up, or a provider asked us to stop."""


class Budget:
    def __init__(self):
        self.web, self.gemini, self.stop_reason = [], [], None
        # What Gemini really answered, so that rejected citations can be inspected.
        self.replies: list[str | None] = []
        self.feeds, self.web_allowed = 0, WEB_LIMIT
        self._sent: set = set()

    def check(self) -> None:
        if self.stop_reason:
            raise Stopped(self.stop_reason)

    def record(self, log: list, host: str, status, started: float) -> None:
        log.append({"host": host, "status": status, "seconds": round(time.monotonic() - started, 2)})
        if status in (429, 503):
            self.stop_reason = f"{host} answered {status}"

    def feed(self, send, *args, **options):
        self.check()
        if self.feeds >= FEEDS_PER_CLAIM or len(self.web) >= self.web_allowed:
            raise Stopped("search budget used")
        self.feeds += 1
        started, status = time.monotonic(), "failed"
        try:
            response = send(*args, **options)
            status = response.status_code
        finally:
            self.record(self.web, GOOGLE_NEWS, status, started)
        self.check()
        return response

    def transport(self, method, url, address, headers, body, *rest):
        if self.stop_reason or len(self.web) >= self.web_allowed:
            raise FetchError(FailureReason.TIME_LIMIT)
        if (method, url, body) in self._sent:  # an automatic retry
            raise FetchError(FailureReason.SERVER_ERROR)
        self._sent.add((method, url, body))
        host, started, status = host_of(url), time.monotonic(), "failed"
        try:
            response = pinned_transport(method, url, address, headers, body, *rest)
            status = response.status
            return response
        finally:
            self.record(self.web, host, status, started)

    def ask(self, send, *args, **options):
        self.check()
        if len(self.gemini) >= GEMINI_LIMIT:
            raise Stopped("Gemini budget used")
        started, status = time.monotonic(), "failed"
        try:
            response = send(*args, **options)
            status = 200
            self.replies.append(getattr(response, "text", None))
            return response
        except Exception as error:
            status = getattr(error, "code", "failed")
            raise
        finally:
            self.record(self.gemini, "gemini", status, started)


class OneAtATime(ArticleIngestor):
    """Read an article only if the budget covers all of its requests."""

    def __init__(self, budget: Budget, store: EvidenceStore):
        super().__init__(client=SafeClient(transport=budget.transport), limits=IngestLimits(max_concurrent=1), store=store)
        self._budget, self._turn = budget, threading.Lock()
        self.skipped: set[str] = set()

    def ingest(self, url, headline=None, publisher=None):
        with self._turn:
            if self._budget.stop_reason or self._budget.web_allowed - len(self._budget.web) < ARTICLE_COST:
                self.skipped.add(url)
                return self.headline_only(url, headline, publisher, FailureReason.TIME_LIMIT)
            return super().ingest(url, headline, publisher)


def connect_budget(budget: Budget) -> None:
    get, client = main.requests.get, main.genai.Client
    main.requests = SimpleNamespace(get=lambda *a, **k: budget.feed(get, *a, **k))

    def limited_client(**options):
        real = client(**options)
        send = real.models.generate_content
        return SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **k: budget.ask(send, **k)), close=real.close
        )

    main.genai = SimpleNamespace(Client=limited_client)
    # Optional search ideas would use Gemini requests that the assessments need.
    main._generate_extra_search_queries = lambda *args, **options: []
    router.connect(main.search_google_news, main.generate_evidence_json)


def check_citations(report, store: EvidenceStore) -> list[dict]:
    """Compare every quote with the article that was read. This cannot judge whether it fits the claim."""
    sources = {source.source_id: source for source in report.sources}
    checked = []
    for claim in report.claims:
        for item in claim.evidence:
            source = sources.get(item.source_id)
            article = store.get(source.article_id) if source else None
            if item.kind.value == "HEADLINE":
                exact = bool(source) and item.quote == source.title
            else:
                exact = bool(article and article.article_text) and item.quote in article.article_text
            checked.append({
                "claim": claim.id, "id": item.evidence_id, "stance": item.stance.value, "kind": item.kind.value,
                "quote": item.quote, "url": item.url, "quote_is_exact": exact,
                "url_is_the_source": bool(source) and item.url == source.url,
            })
    return checked


def outcome(claim, sources: list, with_gemini: bool, stopped: str | None) -> str:
    """Keep provider failures apart from a real UNVERIFIED."""
    if claim.search_status.value != "RESULTS_FOUND":
        return claim.search_status.value
    if not with_gemini:
        full = sum(source.extraction_status.value == "FULL_ARTICLE" for source in sources)
        return "RETRIEVED_FULL_TEXT" if full else "RETRIEVED_HEADLINES_ONLY"
    if claim.verdict is None and stopped:
        return f"STOPPED: {stopped}"
    if claim.verdict is None:
        return claim.assessment_status.value
    return f"VERDICT_{claim.verdict.value}"


def run(claims: list[tuple] = CLAIMS) -> None:
    with_gemini = bool(os.getenv("GEMINI_API_KEY"))
    folder = ROOT / "app" / "data" / "phase2_m5_eval" / datetime.now().strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    budget = Budget()
    connect_budget(budget)
    summary = {
        "kind": "live", "gemini": "used" if with_gemini else "NOT RUN: no GEMINI_API_KEY",
        "model": main.FACTCHECK_MODEL if with_gemini else None,
        "limits": {"gemini": GEMINI_LIMIT, "web": WEB_LIMIT}, "claims": [],
    }
    with tempfile.TemporaryDirectory() as temporary:
        os.environ["FACTSHIELD_RAG_DATA"] = temporary
        ingestor = OneAtATime(budget, EvidenceStore(Path(temporary) / "evidence.db"))
        retriever = HybridRetriever.from_environment(ingestor.store)
        for number, (key, kind, text, recorded, recorded_in) in enumerate(claims):
            entry = {"id": key, "kind": kind, "claim": text, "phase1_verdict": recorded, "phase1_file": recorded_in}
            summary["claims"].append(entry)
            if budget.stop_reason:
                entry["outcome"] = f"NOT_RUN: {budget.stop_reason}"
                continue
            # Leave a fair share for the claims that follow; unused requests pass on to them.
            left = len(claims) - number - 1
            budget.web_allowed = WEB_LIMIT - 6 * left
            budget.feeds = 0

            def retrieval_only(prompt, text=text, asked=[]):
                if not asked:
                    asked.append(True)
                    return {"claims": [{"claim": text, "text": text, "excerpt": text}]}
                (folder / f"{key}-prompt.txt").write_text(prompt)
                raise router.GeminiError(router.AssessmentStatus.GEMINI_FAILED)

            investigator = Investigator(
                main.search_google_news, router._ask_gemini if with_gemini else retrieval_only, ingestor, retriever,
                InvestigationLimits(results_per_claim=3, max_articles=3),
            )
            started = time.monotonic()
            try:
                report = investigator.investigate(text)
            except router.GeminiError as error:
                entry["outcome"] = f"STOPPED: {budget.stop_reason}" if budget.stop_reason else error.status.value
                continue
            finally:
                entry["seconds"] = round(time.monotonic() - started, 1)
                if budget.replies:
                    (folder / f"{key}-gemini-replies.json").write_text(json.dumps(budget.replies, ensure_ascii=False, indent=2))
                    budget.replies = []
            saved = report.model_dump(mode="json")
            if not with_gemini:  # the placeholder answer above is not a result
                saved = {"sources": saved["sources"], "semantic_search": saved["semantic_search"], "checked_at": saved["checked_at"]}
            (folder / f"{key}.json").write_text(json.dumps(saved, ensure_ascii=False, indent=2))
            texts = {source.source_id: ingestor.store.get(source.article_id) for source in report.sources}
            (folder / f"{key}-articles.json").write_text(json.dumps(
                {name: item.article_text for name, item in texts.items() if item and item.article_text}, ensure_ascii=False, indent=2
            ))
            entry |= {
                "outcomes": [outcome(claim, report.sources, with_gemini, budget.stop_reason) for claim in report.claims],
                "verdict": report.verdict.value if with_gemini and report.verdict else None,
                "claim_verdicts": [c.verdict.value if c.verdict else None for c in report.claims] if with_gemini else [],
                "citations": check_citations(report, ingestor.store) if with_gemini else [],
                "sources": [
                    {"id": s.source_id, "publisher": s.publisher, "url": s.url, "extraction": s.extraction_status.value,
                     "same_text_as": s.same_text_as,
                     # TIME_LIMIT would suggest a slow publisher, but this run never asked it.
                     "reason": "REQUEST_LIMIT" if s.url in ingestor.skipped else s.failure_reason.value if s.failure_reason else None} for s in report.sources
                ],
                "semantic_search": report.semantic_search.value if report.semantic_search else None,
            }
    summary |= {
        "stopped": budget.stop_reason, "gemini_requests": len(budget.gemini), "web_requests": len(budget.web),
        "gemini_log": budget.gemini, "web_log": budget.web,
    }
    (folder / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print("Saved in", folder)


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["second"]):
        sys.exit("Use no argument, or: second")
    run(SECOND_CLAIMS if sys.argv[1:] else CLAIMS)
