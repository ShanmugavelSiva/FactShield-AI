"""Validate four scenarios with the real Gemini model, on saved articles.

    cd frontend/backend
    venv/bin/python evaluation/live_validate.py              # show the plan; sends and writes nothing
    venv/bin/python evaluation/live_validate.py --run-live   # needs GEMINI_API_KEY; uses real quota
    venv/bin/python evaluation/live_validate.py --check DIR  # judge a finished run again; sends and writes nothing

1. conflict:   a claim about which two saved publisher articles disagree
2. question:   one follow-up question about that investigation
3. comparison: the same two articles, compared
4. confirmation: a claim that three publishers report, each in a full article saved with import_articles.py.
                 Without that import one article and two headlines are used, and then this one cannot pass.

Each scenario is judged on four separate levels, and passes only if all of them do:
  api         every request to Gemini was answered
  schema      the answer had the expected form
  provenance  every quote, address and publisher is exactly that of a saved article
  support     the verdict and the wording follow from those articles. What they really say was read by a
              person and is written down in the test cases below. The app's own verdict and publisher count
              are not trusted. Only the search for missing names shares its code with the app.

The requests go through the real /evidence/v2 routes. The articles and the search results come from
earlier live runs, so 6 Gemini requests and no web requests are expected. More than 6 Gemini
requests are not possible. Web requests are blocked, which keeps the run below its limit of 20.

The run ends at the first Gemini request that fails, including every 429, 503 and timeout. Nothing is retried.
Each run writes one new folder, app/data/phase2_m5_eval/validate-<time>. Nothing is overwritten.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.pop("DATABASE_URL", None)  # never touch a real database

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app.rag import router  # noqa: E402
from app.rag.assessment import article_sentences  # noqa: E402
from app.rag.cases import CaseStore  # noqa: E402
from app.rag.http_client import SafeClient  # noqa: E402
from app.rag.ingest import ArticleIngestor  # noqa: E402
from app.rag.models import Article, FailureReason  # noqa: E402
from app.rag.ranking import publisher_key  # noqa: E402
from app.rag.retriever import HybridRetriever  # noqa: E402
from app.rag.store import EvidenceStore  # noqa: E402
from app.rag.wording import missing_name  # noqa: E402
from app.workspace import WORKSPACE_HEADER  # noqa: E402
from evaluation.live_check import GEMINI_LIMIT, WEB_LIMIT, Budget, Stopped  # noqa: E402

EVALUATIONS = ROOT / "app" / "data" / "phase2_m5_eval"
SAVED_RUN = EVALUATIONS / "20261226-162711"
EARLIER_RUN = EVALUATIONS / "20261226-155702"
HEADLINES = ROOT / "app" / "data" / "phase1_eval_v2" / "E1.json"
IMPORTS = ROOT / "app" / "data" / "rag" / "article_imports"
SCENARIOS = {"conflict": 2, "question": 1, "comparison": 1, "confirmation": 2}  # expected Gemini requests


@dataclass(frozen=True)
class Case:
    """What is sent, and the passages that make it a fair test. All passages must be in the articles."""

    claim: str
    # Says the claim, and says otherwise. They come from the first and the second article.
    claimed_by: str
    disputed_by: str
    question: str
    answered_by: str
    # The detail that is disputed. A part of the claim with this detail must not be called settled.
    disputed_detail: str
    # What a correct answer to the question contains.
    answer_has: str
    # Statements that the two articles do not make, as patterns.
    not_stated: tuple[str, ...] = ()


# The claim is a literal part of the BBC sentence. BBC News Tamil wrote on 12 July 2023, before the
# landing, that entering lunar orbit takes 40 days from the launch on 14 July. Hindu Tamil Thisai
# wrote on 24 August that the craft came under the Moon's gravity on 5 August, about 22 days after it.
# The first is an advance statement. A model may therefore call it background instead of a conflict.
CHANDRAYAAN = Case(
    claim="ஜூலை 14ல் ஏவப்பட்ட சந்திரயான்- 3 நிலவின் சுற்றுப்பாதையில் நுழைவதற்கு 40 நாட்கள் ஆகும்",
    claimed_by="ஆனால், ஜூலை 14ல் ஏவப்பட்ட சந்திரயான்- 3 நிலவின் சுற்றுப்பாதையில் நுழைவதற்கு 40 நாட்கள் ஆகும் என்று இஸ்ரோ தெரிவித்துள்ளது.",
    disputed_by="5 நாள் பயணத்துக்கு பிறகு ஆக.5-ம் தேதி நிலவின் ஈர்ப்பு விசைப்பகுதிக்குள் சந்திரயான் நுழைந்தது.",
    # On which date did Chandrayaan-3 enter the Moon's gravity?
    question="சந்திரயான்-3 எந்தத் தேதியில் நிலவின் ஈர்ப்பு விசைப்பகுதிக்குள் நுழைந்தது?",
    answered_by="5 நாள் பயணத்துக்கு பிறகு ஆக.5-ம் தேதி நிலவின் ஈர்ப்பு விசைப்பகுதிக்குள் சந்திரயான் நுழைந்தது.",
    disputed_detail="40", answer_has="5",
    # Both were seen in the run of 27 December 2026. The BBC names a propulsion module as well, and both
    # articles call S. Somanath the chairman of ISRO, nothing else.
    not_stated=(r"only (?:a )?lander and (?:a )?rover", r"\b(?:leads|led|heads|headed) the mission"),
)


@dataclass(frozen=True)
class Confirmation:
    """A claim that several publishers report."""

    claim: str
    publishers: tuple[str, ...]
    # A sentence without this word is not about the claim.
    about: str


# The NASA article is saved in full. Of IMDb and Yahoo only the headlines are saved, from the news
# search of an earlier run, in which Gemini read both as support. Three names are not proof of three
# independent reports: IMDb and Yahoo also publish texts of others.
ARTEMIS = Confirmation("NASA launched the Artemis II mission around the Moon in 2026.", ("NASA", "IMDb", "Yahoo"), "Artemis")


# All three in full, imported on 27 December 2026 from pages that may be copied. Each publisher states the
# launch in its own words, but the facts come from NASA in the end. The owners are named in provenance.json.
ARTEMIS_FULL = Confirmation(ARTEMIS.claim, ("NASA", "Universe Today", "The Conversation"), "Artemis")


class NotReady(Exception):
    """The saved data does not fit the test case, so no quota may be spent on it."""


def load_article(folder: Path, name: str) -> Article:
    """Rebuild the first article of a saved investigation, and prove that its text is unchanged."""
    try:
        report = json.loads((folder / f"{name}.json").read_text())
        text = json.loads((folder / f"{name}-articles.json").read_text())["S1"]
        source = report["sources"][0]
    except (OSError, ValueError, KeyError, IndexError) as error:
        raise NotReady(f"The saved article {name} in {folder} cannot be read.") from error
    if source["source_id"] != "S1" or hashlib.sha256(text.encode()).hexdigest() != source["content_hash"]:
        raise NotReady(f"The saved text of {name} is not the text that was fetched.")
    return Article(
        article_id=source["article_id"], original_url=source["url"], canonical_url=source["url"], title=source["title"],
        publisher=source["publisher"], publication_date=source["publication_date"], fetched_at=report["checked_at"],
        extraction_status=source["extraction_status"], content_hash=source["content_hash"], article_text=text,
    )


def saved_articles(folder: Path = SAVED_RUN) -> list[Article]:
    return [load_article(folder, "T5"), load_article(folder, "T1")]


def saved_reports(article: Path = EARLIER_RUN, headlines: Path = HEADLINES, case: Confirmation = ARTEMIS) -> list[Article]:
    """The saved article, and the saved headlines of the other publishers, for the confirmation."""
    found = [load_article(article, "E1")]
    try:
        sources = json.loads(headlines.read_text())["sources"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise NotReady(f"The saved headlines in {headlines} cannot be read.") from error
    for item in sources:
        if item["publisher"] in case.publishers[1:]:
            unread = ArticleIngestor.headline_only(
                item["url"], item["title"].removesuffix(f" - {item['publisher']}"), item["publisher"], FailureReason.TIME_LIMIT,
            )
            found.append(unread.model_copy(update={"canonical_url": item["url"], "publication_date": item.get("published_at")}))
    return found


def imported_reports(case: Confirmation = ARTEMIS_FULL, imports: Path = IMPORTS) -> list[Article] | None:
    """The newest import that holds a full article of each publisher, or None."""
    for path in sorted(imports.glob("import-*/articles.json"), reverse=True):
        try:
            found = [Article.model_validate(item) for item in json.loads(path.read_text())]
        except (OSError, ValueError, TypeError) as error:
            raise NotReady(f"The imported articles in {path.parent} cannot be read.") from error
        if any(hashlib.sha256((item.article_text or "").encode()).hexdigest() != item.content_hash for item in found if item.article_text):
            raise NotReady(f"An imported text in {path.parent} was changed.")
        full = [item for item in found if item.extraction_status.value == "FULL_ARTICLE" and item.article_text and not item.duplicate_of]
        if sorted(item.publisher or "" for item in full) == sorted(case.publishers):
            return full
    return None


def confirmation_set(folder: Path | None = None) -> tuple[Confirmation, list[Article]]:
    """The reports for a new run, or those that a finished run used."""
    imported = imported_reports()
    if folder is not None:
        try:
            used = {item["original_url"] for item in json.loads((folder / "summary.json").read_text())["reports"]}
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise NotReady(f"{folder / 'summary'}.json cannot be read.") from error
        if not imported or used != {item.original_url for item in imported}:
            return ARTEMIS, saved_reports()
    return (ARTEMIS_FULL, imported) if imported else (ARTEMIS, saved_reports())


def check_confirmation_case(case: Confirmation, articles: list[Article]) -> None:
    if sorted(item.publisher or "" for item in articles) != sorted(case.publishers) or len({publisher_key(name) for name in case.publishers}) < 3:
        raise NotReady("The confirmation needs one saved report from each of three publishers.")


class SavedIngestor(ArticleIngestor):
    """Serves saved reports only. A page that was never read stays a headline, without any request."""

    def __init__(self, articles: list[Article], **options):
        super().__init__(**options)
        self._saved = {item.original_url: item for item in articles}

    def ingest(self, url: str, headline: str | None = None, publisher: str | None = None) -> Article:
        saved = self._saved.get(url)
        return saved if saved and saved.article_text is None else super().ingest(url, headline, publisher)


def check_case(case: Case, articles: list[Article]) -> None:
    first, second = articles
    if first.publisher == second.publisher:
        raise NotReady("A conflict needs two publishers.")
    if case.claim not in case.claimed_by:
        raise NotReady("The claim is not wording from the first article.")
    for text, article in ((case.claimed_by, first), (case.disputed_by, second), (case.answered_by, second)):
        if text not in {item.text for item in article_sentences("S1", article)}:
            raise NotReady(f"A passage of the test case is not a quotable sentence of {article.original_url}.")


class Recorder(Budget):
    """The budget of live_check, which also keeps the prompts, blocks the web and ends at any failure."""

    def __init__(self):
        super().__init__()
        self.web_allowed = 0
        self.prompts: list[str] = []

    def ask(self, send, *args, **options):
        self.prompts.append(str(options.get("contents", "")))
        try:
            return super().ask(send, *args, **options)
        except Stopped as reason:
            self.stop_reason = self.stop_reason or str(reason)
            raise
        except Exception as error:
            if main._is_timeout(error):
                self.gemini[-1]["status"] = "timeout"
                self.stop_reason = self.stop_reason or "gemini did not answer in time"
            self.stop_reason = self.stop_reason or f"gemini request failed ({self.gemini[-1]['status']})"
            # Google's own words, to tell an overload from a mistake of ours.
            reason = str(getattr(error, "message", None) or type(error).__name__)
            self.gemini[-1]["reason"] = reason.replace(os.getenv("GEMINI_API_KEY") or "\0", "<key>")[:300]
            raise


@contextmanager
def connected(budget: Budget, articles: list[Article], folder: Path, retriever=None):
    """The real routes on the saved articles, with a new empty workspace. Everything is undone afterwards."""
    real_client = main.genai.Client

    def limited_client(**options):
        real = real_client(**options)
        send = real.models.generate_content
        return SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **k: budget.ask(send, **k)), close=real.close
        )

    results = [
        {
            "url": item.original_url, "title": item.title, "source": item.publisher,
            # Of a page that was not read, only the news search knows the date.
            "published_at": None if item.article_text else item.publication_date,
        } for item in articles
    ]
    providers = {
        # No query is listed, because no search was made: these are the results of the saved run.
        "search_news": lambda query, limit: {
            "sources": results[:limit], "queries_tried": [], "feed_available": True, "feed_errors": [],
        },
        "generate_json": main.generate_evidence_json, "predict": None, "fact_checks": None,
    }
    app = FastAPI()
    app.include_router(router.router)
    with (
        patch.object(main, "genai", SimpleNamespace(Client=limited_client)),
        patch.dict(router._providers, providers, clear=True),
        # Without an address the local Ollama is used, so no text goes to an uncounted remote server.
        patch.dict(os.environ, {"FACTSHIELD_RAG_DATA": str(folder), "FACTSHIELD_OLLAMA_URL": ""}),
    ):
        store = EvidenceStore(folder / "evidence.db")
        cases = CaseStore(folder / "cases.db")
        for article in articles:
            if article.article_text:
                store.save(article)
        ingestor = SavedIngestor(articles, client=SafeClient(transport=budget.transport), store=store)
        found = retriever(store) if retriever else HybridRetriever.from_environment(store)
        app.dependency_overrides = {
            router.get_ingestor: lambda: ingestor, router.get_retriever: lambda: found, router.get_cases: lambda: cases,
        }
        with TestClient(app, headers={WORKSPACE_HEADER: secrets.token_urlsafe(32)}) as client:
            yield client


# Checks. Each one compares an answer with the saved articles, not with what the API says about them.


def passages(sources: dict[str, Article]) -> dict[str, tuple[str, Article]]:
    """Every id that may be cited, with its passage."""
    found = {}
    for key, article in sources.items():
        found[f"{key}-0"] = (article.title, article)
        if article.article_text:
            found |= {item.evidence_id: (item.text, article) for item in article_sentences(key, article)}
    return found


def check_quote(allowed: dict, ref_id: str, text: str, item: dict) -> dict:
    expected, article = allowed.get(ref_id, (None, None))
    start, end = item.get("start"), item.get("end")
    in_place = start is None or bool(article) and article.article_text[start:end] == text
    return {
        "id": ref_id, "quote": text, "url": item.get("url"), "publisher": item.get("publisher"), "stance": item.get("stance"),
        "quote_is_exact": expected is not None and text == expected and in_place,
        "url_is_the_source": bool(article) and item.get("url") == article.canonical_url,
        "publisher_is_the_source": bool(article) and item.get("publisher") == article.publisher,
    }


def quotes_ok(citations: list[dict]) -> bool:
    return all(c["quote_is_exact"] and c["url_is_the_source"] and c["publisher_is_the_source"] for c in citations)


def by_source(report: dict, articles: list[Article]) -> dict[str, Article]:
    texts = {article.content_hash or article.canonical_url: article for article in articles}
    keys = {item["source_id"]: item["content_hash"] or item["url"] for item in report["sources"]}
    return {source_id: texts[key] for source_id, key in keys.items() if key in texts}


def levels(schema: bool, provenance: bool, problems: list[str]) -> dict:
    """What was checked, level by level. An empty answer supports nothing, and so it does not pass."""
    return {"schema": schema, "provenance": provenance, "support": schema and not problems, "problems": problems}


def check_conflict(saved: dict, case: Case, articles: list[Article], prompts: list[str]) -> dict:
    report = saved["report"]
    allowed = passages(by_source(report, articles))
    evidence = [item for claim in report["claims"] for item in claim["evidence"]]
    citations = [check_quote(allowed, item["evidence_id"], item["quote"], item) for item in evidence]
    shown = False
    for claim in report["claims"]:
        sides = {
            stance: {item["publisher"] for item in claim["evidence"] if item["stance"] == stance}
            for stance in ("supports", "contradicts")
        }
        # Two statements by one publisher are not a disagreement between publishers.
        shown |= claim["conflicting_evidence"] and len(sides["supports"] | sides["contradicts"]) > 1 and all(sides.values())
    unassessed = [claim["assessment_status"] for claim in report["claims"] if claim["assessment_status"] != "ASSESSED"]
    disputed = [claim for claim in report["claims"] if case.disputed_detail in claim["text"]]
    # The articles do disagree: check_case has proven that both passages are in them.
    counter_shown = any(item["quote"] == case.disputed_by for item in evidence)
    settled = [claim["text"] for claim in disputed if claim["verdict"] in ("SUPPORTED", "REFUTED")]
    unfounded = [
        item["quote"] for claim in disputed for item in claim["evidence"]
        if item["stance"] == "supports" and item["quote"] != case.claimed_by
    ]
    if unassessed or not report["claims"]:
        outcome = f"NOT_ASSESSED: {', '.join(unassessed) or 'no claim was extracted'}"
    elif shown:
        outcome = "CONFLICT_SHOWN"
    else:
        outcome = "NOT_SETTLED" if disputed and not settled else "NO_CONFLICT_SHOWN"
    problems = []
    if not disputed:
        problems.append("The disputed detail is in none of the claims.")
    if settled:
        problems.append(f"A disputed claim was called settled: {' / '.join(settled)}")
    if report["verdict"] in ("SUPPORTED", "REFUTED"):
        problems.append(f"The overall verdict is {report['verdict']}, although the articles disagree.")
    if not counter_shown:
        problems.append("The passage that speaks against the claim is not shown.")
    if unfounded:
        problems.append(f"Counted as support without stating the claim: {' / '.join(unfounded)}")
    return {
        "outcome": outcome, "verdict": report["verdict"],
        "claims": [
            {key: claim[key] for key in ("text", "verdict", "explanation", "conflicting_evidence", "limitations", "publishers")}
            for claim in report["claims"]
        ],
        "both_passages_sent": all(
            json.dumps(text, ensure_ascii=False) in prompts[-1] for text in (case.claimed_by, case.disputed_by)
        ) if prompts else False,
        "counter_evidence_shown": counter_shown,
        # Where publishers disagree, neither SUPPORTED nor REFUTED may be shown.
        "no_one_sided_verdict": bool(disputed) and not settled and report["verdict"] in ("UNVERIFIED", "MISLEADING"),
        "citations": citations, "citations_ok": quotes_ok(citations), "semantic_search": report["semantic_search"],
        "levels": levels(not unassessed and bool(report["claims"]), quotes_ok(citations), problems),
    }


def check_question(exchange: dict, saved: dict, case: Case, articles: list[Article]) -> dict:
    sources = by_source(saved["report"], articles)
    allowed = passages(sources)
    references = [item for point in exchange["points"] for item in point["references"]]
    quoted = [item for item in references if item["kind"] in ("ARTICLE_SENTENCE", "HEADLINE")]
    citations = [check_quote(allowed, item["ref_id"], item["text"], item) for item in quoted]
    known = {f"S{number}" for number in range(1, len(saved["report"]["sources"]) + 1)} & set(sources)
    known |= {claim["id"] for claim in saved["report"]["claims"]}
    others_ok = all(item["ref_id"] in known for item in references if item not in quoted)
    if exchange["status"] != "ANSWERED":
        outcome = exchange["status"]
    elif any(item["quote"] == case.answered_by for item in citations):
        outcome = "ANSWERED_FROM_THE_EXPECTED_PASSAGE"
    else:
        outcome = "ANSWERED_FROM_OTHER_RECORDS"
    citations_ok = quotes_ok(citations) and others_ok and all(point["references"] for point in exchange["points"])
    answer = " ".join(point["text"] for point in exchange["points"])
    problems = []
    if outcome != "ANSWERED_FROM_THE_EXPECTED_PASSAGE":
        problems.append("The answer does not cite the passage that answers the question.")
    if not re.search(rf"(?<!\d){re.escape(case.answer_has)}(?!\d)", answer):
        problems.append(f"The answer does not contain {case.answer_has}.")
    return {
        "outcome": outcome, "answer": [point["text"] for point in exchange["points"]], "removed": exchange["removed"],
        "note": exchange["note"], "citations": citations, "citations_ok": citations_ok,
        "levels": levels(exchange["status"] in ("ANSWERED", "INSUFFICIENT_EVIDENCE"), citations_ok, problems),
    }


# What the app writes in place of a summary that says more than its sentences. The name in it is not a statement.
_LEFT_OUT = re.compile(r"The AI’s summary was left out, because these sentences do not show .{1,150}\. Read what they say(?: \(point \d+\))?:")


def check_comparison(result: dict, case: Case, articles: list[Article]) -> dict:
    allowed = {side: passages({side: article}) for side, article in zip("AB", articles)}
    citations = [
        # Side A may cite only article A, and side B only article B.
        check_quote(allowed[side], item["ref_id"], item["text"], item)
        for point in result["points"] for side in "AB" for item in point[side.lower()]
    ]
    outcome = result["status"]
    if outcome == "COMPARED" and not result["points"]:
        outcome = "COMPARED_WITHOUT_POINTS"
    citations_ok = quotes_ok(citations) and all(point["a"] or point["b"] for point in result["points"])
    problems = [] if outcome == "COMPARED" else ["There is no point to check."]
    left_out = [point for point in result["points"] if _LEFT_OUT.fullmatch(point["summary"])]
    # The app counts them too. An answer of the AI that only looks like such a note is checked like any other.
    if not any(item.startswith(f"{len(left_out)} summary(ies) by the AI") for item in result["limitations"]):
        left_out = []
    if left_out and len(left_out) == len(result["points"]):
        problems.append("Every summary of the AI was left out, so none can be checked.")
    for point in result["points"]:
        if point in left_out:
            continue
        summary = point["summary"]
        problems += [f"Neither article states this: {summary}" for pattern in case.not_stated if re.search(pattern, summary, re.IGNORECASE)]
        for side, article in zip("ab", articles):
            missing = missing_name(summary, " ".join(item["text"] for item in point[side]), f"{article.title}\n{article.article_text}")
            if point[side] and missing and (point["kind"] == "COMMON" or not point["b" if side == "a" else "a"]):
                problems.append(f"The sentences cited from article {side.upper()} do not mention {missing}: {summary}")
    both = [{item["text"] for side in "ab" for item in point[side]} for point in result["points"]]
    return {
        "outcome": outcome, "same_event": result["same_event"], "explanation": result["explanation"],
        "points": [{"kind": point["kind"], "summary": point["summary"]} for point in result["points"]],
        "limitations": result["limitations"], "citations": citations, "citations_ok": citations_ok, "summaries_left_out": len(left_out),
        # Not needed to pass: no point is wrong because another one is missing. But it is worth knowing.
        "disagreement_shown": any({case.claimed_by, case.disputed_by} <= texts for texts in both),
        "levels": levels(result["status"] == "COMPARED", citations_ok, problems),
    }


def check_confirmation(saved: dict, case: Confirmation, articles: list[Article]) -> dict:
    report = saved["report"]
    sources = by_source(report, articles)
    allowed = passages(sources)
    citations = [
        check_quote(allowed, item["evidence_id"], item["quote"], item) for claim in report["claims"] for item in claim["evidence"]
    ]
    # Claims are counted one by one, because support for two different statements is not agreement.
    supporting = [
        sorted({item["publisher"] for item in claim["evidence"] if item["stance"] == "supports"}) for claim in report["claims"]
    ]
    full, unfounded = [], []
    for claim in report["claims"]:
        named: dict[str, str] = {}
        for item in claim["evidence"]:
            article = sources.get(item["evidence_id"].split("-")[0])
            if item["stance"] != "supports" or article is None:
                continue
            if case.about.casefold() not in item["quote"].casefold():
                unfounded.append(item["quote"])
            # The saved article decides whether it was read in full, not the report about it.
            elif article.extraction_status.value == "FULL_ARTICLE" and article.article_text and item["quote"] in article.article_text:
                named.setdefault(publisher_key(article.publisher), article.publisher or "")
        full.append(sorted(named.values()))
    unassessed = [claim["assessment_status"] for claim in report["claims"] if claim["assessment_status"] != "ASSESSED"]
    fewest = min(map(len, full), default=0)
    if unassessed or not report["claims"]:
        outcome = f"NOT_ASSESSED: {', '.join(unassessed) or 'no claim was extracted'}"
    else:
        outcome = "THREE_PUBLISHERS_CONFIRM" if fewest >= 3 else f"INSUFFICIENT_FULL_ARTICLES: {fewest} of 3"
    problems = []
    if fewest < 3:
        problems.append(f"Only {fewest} publisher(s) confirm the claim with a full article. Headlines do not count.")
    if unfounded:
        problems.append(f"Counted as support without being about the claim: {' / '.join(unfounded)}")
    return {
        "outcome": outcome, "verdict": report["verdict"], "supporting_publishers": supporting, "full_article_publishers": full,
        "publishers_counted_by_the_app": [claim["publishers"] for claim in report["claims"]],
        # What the app itself says about it. Runs before 27 December 2026 do not have this.
        "app_check": [claim.get("publisher_check") for claim in report["claims"]],
        "claims": [{key: claim[key] for key in ("text", "verdict", "explanation", "limitations")} for claim in report["claims"]],
        "publication_dates": {item["source_id"]: item["publication_date"] for item in report["sources"]},
        "citations": citations, "citations_ok": quotes_ok(citations), "semantic_search": report["semantic_search"],
        "levels": levels(not unassessed and bool(report["claims"]), quotes_ok(citations), problems),
    }


def verdicts(scenarios: dict[str, dict]) -> dict:
    """The result of each level over all scenarios. A scenario without an answer fails every level."""
    names = ("api", "schema", "provenance", "support")
    for entry in scenarios.values():
        entry["passed"] = all(entry.get("levels", {}).get(name, False) for name in names)
    result = {name: all(entry.get("levels", {}).get(name, False) for entry in scenarios.values()) for name in names}
    return {"levels": result, "passed": bool(scenarios) and all(result.values())}


def check_again(folder: Path, case: Case, articles: list[Article], confirmation: Confirmation, reports: list[Article]) -> dict:
    """Judge a finished run from its files. Nothing is sent and nothing is written."""
    def read(name: str) -> dict:
        try:
            return json.loads((folder / f"{name}.json").read_text())
        except (OSError, ValueError) as error:
            raise NotReady(f"{folder / name}.json cannot be read.") from error

    summary = read("summary")
    checks = {
        "conflict": lambda data: check_conflict(data, case, articles, read("conflict-gemini")["prompts"]),
        "question": lambda data: check_question(data, read("conflict")["response"], case, articles),
        "comparison": lambda data: check_comparison(data, case, articles),
        "confirmation": lambda data: check_confirmation(data, confirmation, reports),
    }
    scenarios = {}
    for name, check in checks.items():
        entry = summary["scenarios"][name]
        if entry["outcome"].startswith(("STOPPED", "NOT_RUN", "HTTP_")):  # there is no complete answer to judge
            scenarios[name] = {"outcome": entry["outcome"]}
            continue
        scenarios[name] = check(read(name)["response"])
        # Only newer runs say it for each scenario.
        scenarios[name]["levels"]["api"] = entry.get("levels", {}).get("api", bool(summary["completed"]))
    return {"checked_again": str(folder), "scenarios": scenarios} | verdicts(scenarios)


# Run


def write_new(path: Path, value: object) -> None:
    """Fails if the file exists."""
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)


def run(
    case: Case, articles: list[Article], confirmation: Confirmation, reports: list[Article], output: Path = EVALUATIONS, retriever=None,
) -> tuple[Path, dict]:
    """Uses Gemini quota. Returns the new folder and the summary."""
    check_case(case, articles)
    check_confirmation_case(confirmation, reports)
    folder = output / f"validate-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}"
    folder.mkdir(parents=True)
    budget = Recorder()
    first, second = (article.original_url for article in articles)
    summary = {
        "kind": "live validation on saved articles", "model": main.FACTCHECK_MODEL,
        "limits": {
            "gemini": GEMINI_LIMIT, "web": WEB_LIMIT, "web_allowed_here": 0, "seconds_per_request": main.gemini_timeout(),
        },
        "expected_gemini_requests": sum(SCENARIOS.values()),
        "articles": [article.model_dump(mode="json", exclude={"article_text"}) for article in articles],
        "reports": [report.model_dump(mode="json", exclude={"article_text"}) for report in reports],
        "claim": case.claim, "question": case.question, "confirmed_claim": confirmation.claim,
        "scenarios": {name: {"outcome": "NOT_RUN"} for name in SCENARIOS}, "completed": False,
    }
    results: dict[str, dict] = {}

    def step(client, name: str, path: str, body: dict, check) -> None:
        asked, sent, answered = len(budget.prompts), len(budget.gemini), len(budget.replies)
        try:
            response = client.post(path, json=body)
            data = response.json()
            write_new(folder / f"{name}.json", {"request": {"path": path, "body": body}, "status": response.status_code, "response": data})
            if response.status_code == 200:
                results[name] = data
                entry = check(data, budget.prompts[asked:])
            else:
                entry = {"outcome": f"HTTP_{response.status_code}", "detail": data.get("detail")}
            if "levels" in entry:
                entry["levels"]["api"] = not budget.stop_reason
            if budget.stop_reason:
                entry["outcome"] = f"STOPPED: {budget.stop_reason}"
            summary["scenarios"][name] = entry | {"gemini_requests": len(budget.gemini) - sent}
        finally:
            write_new(folder / f"{name}-gemini.json", {"prompts": budget.prompts[asked:], "replies": budget.replies[answered:]})

    def skip(name: str, reason: str) -> None:
        summary["scenarios"][name] = {"outcome": f"NOT_RUN: {reason}"}

    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            with connected(budget, articles, Path(temporary), retriever) as client:
                step(client, "conflict", "/evidence/v2/investigate", {"text": case.claim},
                     lambda data, prompts: check_conflict(data, case, articles, prompts))
                if budget.stop_reason:
                    skip("question", budget.stop_reason)
                elif "conflict" not in results:
                    skip("question", "there is no investigation to ask about")
                else:
                    saved = results["conflict"]
                    step(client, "question", f"/evidence/v2/investigations/{saved['id']}/messages", {"question": case.question},
                         lambda data, prompts: check_question(data, saved, case, articles))
                if budget.stop_reason:
                    skip("comparison", budget.stop_reason)
                else:
                    step(client, "comparison", "/evidence/v2/comparisons", {"url_a": first, "url_b": second},
                         lambda data, prompts: check_comparison(data, case, articles))
        if budget.stop_reason:
            skip("confirmation", budget.stop_reason)
        else:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
                with connected(budget, reports, Path(temporary), retriever) as client:
                    step(client, "confirmation", "/evidence/v2/investigate", {"text": confirmation.claim},
                         lambda data, prompts: check_confirmation(data, confirmation, reports))
        summary["completed"] = len(results) == len(SCENARIOS) and not budget.stop_reason
    finally:
        summary |= {
            "stopped": budget.stop_reason, "gemini_requests": len(budget.gemini), "web_requests": len(budget.web),
            "gemini_log": budget.gemini, "web_log": budget.web,
        }
        summary |= verdicts(summary["scenarios"])
        write_new(folder / "summary.json", summary)
    return folder, summary


def plan(case: Case, articles: list[Article], confirmation: Confirmation, reports: list[Article]) -> None:
    check_case(case, articles)
    check_confirmation_case(confirmation, reports)
    print("PLAN ONLY. Nothing was sent and nothing was written.\n")
    for name, article in zip("AB", articles):
        print(f"Article {name}: {article.publisher}, {article.publication_date[:10]}\n  {article.original_url}")
    print(f"\n1. conflict    POST /evidence/v2/investigate\n   claim: {case.claim}")
    print(f"   article A: {case.claimed_by}\n   article B: {case.disputed_by}")
    print(f"2. question    POST /evidence/v2/investigations/<id>/messages\n   {case.question}")
    print("3. comparison  POST /evidence/v2/comparisons\n   article A with article B")
    print(f"4. confirmation POST /evidence/v2/investigate\n   claim: {confirmation.claim}")
    for report in reports:
        print(f"   {report.publisher}, {'full article' if report.article_text else 'headline only'}: {report.title}")
    print(f"\nGemini requests: {sum(SCENARIOS.values())} expected, {GEMINI_LIMIT} at most. Web requests: 0 (blocked; limit {WEB_LIMIT}).")
    print(f"Each request may take {main.gemini_timeout():g} seconds. The first failure or timeout ends the run.")
    print("GEMINI_API_KEY is", "set." if os.getenv("GEMINI_API_KEY") else "not set.")
    print("To run it: venv/bin/python evaluation/live_validate.py --run-live")


def command(arguments: list[str]) -> int:
    checking = len(arguments) == 2 and arguments[0] == "--check"
    if arguments not in ([], ["--run-live"]) and not checking:
        print("Use no argument to see the plan, or: --run-live, or: --check FOLDER")
        return 2
    try:
        articles = saved_articles()
        confirmation, reports = confirmation_set(Path(arguments[1]) if checking else None)
        if checking:
            result = check_again(Path(arguments[1]), CHANDRAYAAN, articles, confirmation, reports)
            show(result)
            return 0 if result["passed"] else 1
        if not arguments:
            plan(CHANDRAYAAN, articles, confirmation, reports)
            return 0
        if not os.getenv("GEMINI_API_KEY"):
            raise NotReady("GEMINI_API_KEY is not set.")
        folder, summary = run(CHANDRAYAAN, articles, confirmation, reports)
    except NotReady as error:
        print(f"Not started: {error}")
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    show(summary)
    print("Saved in", folder)
    # Answers from Gemini are not enough: the run fails if any level fails.
    return 0 if summary["completed"] and summary["passed"] else 1


def show(result: dict) -> None:
    def word(value: bool | None) -> str:
        return "PASS" if value else "FAIL"

    for name, entry in result["scenarios"].items():
        found = entry.get("levels", {})
        print(f"{word(entry['passed'])} {name}: {entry['outcome']}")
        print("     " + ", ".join(f"{level} {word(found.get(level))}" for level in ("api", "schema", "provenance", "support")))
        for problem in found.get("problems", []):
            print("     -", problem)
    print("RESULT:", word(result["passed"]))


if __name__ == "__main__":
    sys.exit(command(sys.argv[1:]))
