"""Tests for evaluation/live_validate.py. Gemini is faked and nothing here uses the internet.

The scenarios run through the real routes, once on invented fixtures and once on the saved articles.
Those are not in the repository, so the second group is skipped where they are missing.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import main
from app.limits import limiter
from app.rag import router
from app.rag.http_client import FetchError
from app.rag.ingest import ArticleIngestor, _article_id
from app.rag.models import Article, ExtractionStatus, FailureReason
from app.rag.retriever import HybridRetriever
from evaluation import live_check, live_validate as live

OPENED = "The river bridge in Sampletown opened to traffic after 40 days of repair work."
DELAYED = "The river bridge in Sampletown opened to traffic after 22 days of repair work."
CASE = live.Case(
    claim="The river bridge in Sampletown opened to traffic after 40 days of repair work",
    claimed_by=OPENED, disputed_by=DELAYED,
    question="After how many days did the bridge open according to the second report?", answered_by=DELAYED,
    disputed_detail="40", answer_has="22", not_stated=(r"\bleads the works\b",),
)
FILLER = " Residents of the town had waited for the crossing since the spring floods. The mayor thanked the engineers for their patience."


def article(name: str, text: str) -> Article:
    url = f"https://{name}.example/bridge"
    return Article(
        article_id=_article_id(url), original_url=url, canonical_url=url, publisher=name.title(), title=f"Bridge report by {name}",
        publication_date="2026-03-08", fetched_at="2026-03-09T00:00:00+00:00", article_text=text,
        content_hash=hashlib.sha256(text.encode()).hexdigest(), extraction_status=ExtractionStatus.FULL_ARTICLE,
    )


CONFIRMATION = live.Confirmation("The river bridge in Sampletown opened to traffic.", ("Harbour", "Valley", "Hilltop"), "bridge")
CONFIRMED = "The river bridge in Sampletown opened to traffic on Sunday."


def headline(name: str, title: str) -> Article:
    url = f"https://{name}.example/bridge"
    return ArticleIngestor.headline_only(url, title, name.title(), FailureReason.TIME_LIMIT).model_copy(
        update={"canonical_url": url, "publication_date": "2026-03-10T00:00:00+00:00"}
    )


REPORTS = [
    article("harbour", CONFIRMED + FILLER), headline("valley", "Sampletown river bridge opened to traffic"),
    headline("hilltop", "Traffic returns as Sampletown bridge opened"),
]
FULL_REPORTS = [
    REPORTS[0], article("valley", "The Sampletown river bridge opened to traffic this weekend, the council said. Buses use it again."),
    article("hilltop", "Cars crossed the river bridge in Sampletown on Sunday after it opened to traffic. Ferries stop next month."),
]
ALL_FULL = tuple(item.article_text.split(". ")[0] + "." for item in FULL_REPORTS)
ARTICLES = [article("morning", OPENED + FILLER), article("evening", DELAYED + " Shops near the river reported more visitors.")]


LIVE_RUN = "validate-20261227-091740-086633"


class ProviderError(Exception):
    def __init__(self, code):
        super().__init__(f"error {code}")
        self.code = code


class FakeClient:
    """Stands in for genai.Client. It finds the ids of the passages in the prompt, as Gemini has to."""

    def __init__(self, case=CASE, fail_at=None, code=429, confirmation=CONFIRMATION, support=(CONFIRMED, *(item.title for item in REPORTS[1:])), **changes):
        self.confirmation, self.support = confirmation, support
        self.case, self.fail_at, self.code, self.changes, self.kinds = case, fail_at, code, changes, []

    def __call__(self, **options):
        return SimpleNamespace(models=SimpleNamespace(generate_content=self.generate), close=lambda: None)

    def generate(self, *, model, contents, config):
        kind = next((name for name, mark in {
            "assess": "Assess each CLAIM", "question": "ONE finished news investigation", "compare": "You compare two news articles",
        }.items() if mark in contents), "claims")
        self.kinds.append(kind)
        if self.fail_at == len(self.kinds):
            raise ProviderError(self.code)
        answer = self.changes.get(kind) or getattr(self, kind)
        return SimpleNamespace(text=json.dumps(answer(contents), ensure_ascii=False))

    @staticmethod
    def id_of(prompt, text):
        return re.search(r'"id": "([^"]+)"[^{}]*?"text": ' + re.escape(json.dumps(text, ensure_ascii=False)), prompt).group(1)

    def claims(self, prompt):
        claim = self.confirmation.claim if self.confirmation.claim in prompt else self.case.claim
        return {"claims": [{"text": claim, "excerpt": claim}]}

    def assess(self, prompt):
        if self.confirmation.claim in prompt:
            return {"assessments": [{"claim_id": "C1", "verdict": "SUPPORTED", "evidence": [
                {"id": self.id_of(prompt, text), "stance": "supports"} for text in self.support
            ]}]}
        return {"assessments": [{"claim_id": "C1", "verdict": "UNVERIFIED", "evidence": [
            {"id": self.id_of(prompt, self.case.claimed_by), "stance": "supports"},
            {"id": self.id_of(prompt, self.case.disputed_by), "stance": "contradicts"},
        ]}]}

    def question(self, prompt):
        return {"answered": True, "points": [{"text": self.case.answered_by, "refs": [self.id_of(prompt, self.case.answered_by)]}]}

    def compare(self, prompt):
        return {"same_event": True, "entities": [], "points": [{
            "kind": "CONTRADICTION", "summary": "The reports give different times.",
            "a": [self.id_of(prompt, self.case.claimed_by)], "b": [self.id_of(prompt, self.case.disputed_by)],
        }]}


class Offline(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)
        for guard in (
            patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
            patch.object(socket.socket, "connect", side_effect=AssertionError("network used")),
            patch.object(live_check, "pinned_transport", side_effect=AssertionError("web request sent")),
        ):
            guard.start()
            self.addCleanup(guard.stop)

    def validate(self, client, case=CASE, articles=ARTICLES, confirmation=CONFIRMATION, reports=REPORTS):
        with patch.object(main.genai, "Client", client), contextlib.redirect_stdout(io.StringIO()):
            return live.run(case, articles, confirmation, reports, self.output, HybridRetriever)


class ScenarioTests(Offline):
    def test_all_scenarios(self):
        client = FakeClient()
        folder, summary = self.validate(client)
        self.assertEqual(client.kinds, ["claims", "assess", "question", "compare", "claims", "assess"])
        self.assertTrue(summary["completed"])
        self.assertEqual((summary["gemini_requests"], summary["web_requests"]), (6, 0))
        self.assertEqual({key: item["gemini_requests"] for key, item in summary["scenarios"].items()}, live.SCENARIOS)
        conflict, question, comparison, confirmation = summary["scenarios"].values()

        self.assertEqual((conflict["outcome"], conflict["verdict"]), ("CONFLICT_SHOWN", "UNVERIFIED"))
        self.assertTrue(conflict["both_passages_sent"] and conflict["no_one_sided_verdict"])
        self.assertEqual(
            [(item["quote"], item["stance"], item["url"]) for item in conflict["citations"]],
            [(OPENED, "supports", ARTICLES[0].original_url), (DELAYED, "contradicts", ARTICLES[1].original_url)],
        )
        self.assertEqual(question["outcome"], "ANSWERED_FROM_THE_EXPECTED_PASSAGE")
        self.assertEqual([item["quote"] for item in question["citations"]], [DELAYED])
        self.assertEqual(comparison["outcome"], "COMPARED")
        self.assertEqual([item["quote"] for item in comparison["citations"]], [OPENED, DELAYED])
        # Three publishers support it, but two of them only with a headline.
        self.assertEqual((confirmation["outcome"], confirmation["verdict"]), ("INSUFFICIENT_FULL_ARTICLES: 1 of 3", "SUPPORTED"))
        self.assertEqual(confirmation["full_article_publishers"], [["Harbour"]])
        self.assertEqual([item["passed"] for item in summary["scenarios"].values()], [True, True, True, False])
        self.assertEqual((summary["passed"], summary["levels"]), (False, {"api": True, "schema": True, "provenance": True, "support": False}))
        self.assertEqual((confirmation["supporting_publishers"], confirmation["publishers_counted_by_the_app"]), ([["Harbour", "Hilltop", "Valley"]], [3]))
        self.assertEqual({item["quote"] for item in confirmation["citations"]}, {CONFIRMED, REPORTS[1].title, REPORTS[2].title})
        self.assertEqual(confirmation["publication_dates"], {"S1": "2026-03-08", "S2": "2026-03-10T00:00:00+00:00", "S3": "2026-03-10T00:00:00+00:00"})
        self.assertTrue(all(item["citations_ok"] for item in summary["scenarios"].values()))

        saved = {path.name for path in folder.iterdir()}
        self.assertEqual(saved, {"summary.json"} | {f"{name}{end}.json" for name in live.SCENARIOS for end in ("", "-gemini")})
        self.assertNotIn("test-key", "".join(path.read_text() for path in folder.iterdir()))

    def test_fewer_publishers_are_not_called_three(self):
        for support, count in ((ALL_FULL[:2], 2), (ALL_FULL[:1], 1)):
            confirmation = self.validate(FakeClient(support=support), reports=FULL_REPORTS)[1]["scenarios"]["confirmation"]
            self.assertEqual((confirmation["outcome"], confirmation["citations_ok"], confirmation["passed"]),
                             (f"INSUFFICIENT_FULL_ARTICLES: {count} of 3", True, False))

    def test_a_run_passes_only_with_three_full_articles(self):
        summary = self.validate(FakeClient(support=ALL_FULL), reports=FULL_REPORTS)[1]
        confirmation = summary["scenarios"]["confirmation"]
        self.assertEqual((confirmation["outcome"], confirmation["app_check"][0]["passed"]), ("THREE_PUBLISHERS_CONFIRM", True))
        self.assertTrue(summary["passed"] and all(summary["levels"].values()), summary["scenarios"])

    def test_wrong_answers_fail_although_every_request_succeeded(self):
        def supported(prompt):
            if CONFIRMATION.claim + '"' in prompt:
                return FakeClient(support=ALL_FULL).assess(prompt)
            return {"assessments": [{"claim_id": "C1", "verdict": "SUPPORTED", "evidence": [{"id": FakeClient.id_of(prompt, OPENED), "stance": "supports"}]}]}

        def compared(prompt):
            return {"same_event": True, "points": [{"kind": "ONLY_A", "summary": "The mayor leads the works.", "b": [],
                                                    "a": [FakeClient.id_of(prompt, "The mayor thanked the engineers for their patience.")]}]}

        def question(prompt):
            return {"answered": True, "points": [{"text": "It opened again.", "refs": [FakeClient.id_of(prompt, OPENED)]}]}

        for changes, failed in (({"assess": supported}, "conflict"), ({"compare": compared}, "comparison"), ({"question": question}, "question")):
            # The rules of the app are switched off, so that the script has to notice the mistake alone.
            with (
                patch("app.rag.assessment._overlooked", return_value=[]), patch("app.rag.compare._support", return_value=None),
                self.subTest(failed),
            ):
                limiter.reset()
                summary = self.validate(FakeClient(support=ALL_FULL, **changes), reports=FULL_REPORTS)[1]
                self.assertTrue(summary["completed"] and summary["levels"]["api"] and summary["levels"]["provenance"])
                self.assertEqual([name for name, item in summary["scenarios"].items() if not item["passed"]], [failed])
                self.assertFalse(summary["passed"])
                if failed == "conflict":
                    self.assertFalse(summary["scenarios"]["conflict"]["no_one_sided_verdict"])

    def test_no_conflict_is_reported_as_such(self):
        def one_sided(prompt):
            return {"assessments": [{"claim_id": "C1", "verdict": "REFUTED", "evidence": [
                {"id": FakeClient.id_of(prompt, OPENED), "stance": "context"},
                {"id": FakeClient.id_of(prompt, DELAYED), "stance": "contradicts"},
            ]}]}

        # The app itself refuses this answer now. Here the script has to judge a REFUTED that got through.
        with patch("app.rag.assessment._overlooked", return_value=[]):
            conflict = self.validate(FakeClient(assess=one_sided))[1]["scenarios"]["conflict"]
        self.assertEqual((conflict["outcome"], conflict["verdict"]), ("NO_CONFLICT_SHOWN", "REFUTED"))
        self.assertFalse(conflict["no_one_sided_verdict"] or conflict["passed"])

    def test_each_mistake_is_named(self):
        def problems(verdict, overall, *cited):
            keys = {OPENED: "S1-1", DELAYED: "S2-1"}
            sources = [{"source_id": f"S{n}", "content_hash": item.content_hash, "url": item.original_url} for n, item in enumerate(ARTICLES, start=1)]
            return live.check_conflict({"report": {"verdict": overall, "sources": sources, "semantic_search": None, "claims": [{
                "text": CASE.claim, "verdict": verdict, "explanation": "", "limitations": [], "publishers": 1, "conflicting_evidence": False,
                "assessment_status": "ASSESSED", "evidence": [
                    {"evidence_id": keys[text], "quote": text, "stance": stance, "url": ARTICLES[text == DELAYED].original_url,
                     "publisher": ARTICLES[text == DELAYED].publisher} for text, stance in cited],
            }]}}, CASE, ARTICLES, [])

        good = problems("UNVERIFIED", "UNVERIFIED", (OPENED, "supports"), (DELAYED, "context"))
        self.assertEqual((good["outcome"], good["levels"]["problems"], good["no_one_sided_verdict"]), ("NOT_SETTLED", [], True))
        for found, words in (
            (problems("SUPPORTED", "UNVERIFIED", (OPENED, "supports"), (DELAYED, "context")), "called settled"),
            (problems("UNVERIFIED", "SUPPORTED", (OPENED, "supports"), (DELAYED, "context")), "overall verdict is SUPPORTED"),
            (problems("UNVERIFIED", "UNVERIFIED", (OPENED, "supports")), "speaks against the claim is not shown"),
            (problems("UNVERIFIED", "UNVERIFIED", (DELAYED, "supports")), "without stating the claim"),
        ):
            self.assertEqual(len(found["levels"]["problems"]), 1, found["levels"]["problems"])
            self.assertIn(words, found["levels"]["problems"][0])
            self.assertFalse(found["levels"]["support"])

    def test_two_statements_of_one_publisher_are_not_a_conflict(self):
        saved = {"report": {"verdict": "UNVERIFIED", "sources": [], "semantic_search": None, "claims": [{
            "text": "", "verdict": "UNVERIFIED", "explanation": "", "limitations": [], "publishers": 1,
            "conflicting_evidence": True, "assessment_status": "ASSESSED",
            "evidence": [{"evidence_id": f"S1-{n}", "quote": "", "publisher": "One", "stance": stance}
                         for n, stance in ((1, "supports"), (2, "contradicts"))],
        }]}}
        self.assertEqual(live.check_conflict(saved, CASE, ARTICLES, [])["outcome"], "NO_CONFLICT_SHOWN")
        self.assertFalse(live.check_conflict(saved, CASE, ARTICLES, [])["levels"]["support"])

    def test_invented_ids_and_figures_never_become_evidence(self):
        made_up = FakeClient(
            assess=lambda prompt: {"assessments": [{"claim_id": "C1", "verdict": "SUPPORTED", "evidence": [{"id": "S9-9", "stance": "supports"}]}]},
            question=lambda prompt: {"points": [{"text": "It took 99 days.", "refs": [FakeClient.id_of(prompt, DELAYED)]}]},
            compare=lambda prompt: {"same_event": True, "points": [{"kind": "COMMON", "summary": "Same.", "a": ["B-1"], "b": ["A-1"]}]},
        )
        conflict, question, comparison, _ = self.validate(made_up)[1]["scenarios"].values()
        self.assertEqual((conflict["verdict"], conflict["citations"]), ("UNVERIFIED", []))
        self.assertEqual((question["outcome"], question["removed"]), ("INSUFFICIENT_EVIDENCE", 1))
        self.assertEqual((comparison["outcome"], comparison["citations"]), ("COMPARED_WITHOUT_POINTS", []))

    def test_a_note_of_the_app_is_not_a_statement_of_the_ai(self):
        def compared(prompt):
            ids = {"a": [FakeClient.id_of(prompt, CASE.claimed_by)], "b": [FakeClient.id_of(prompt, CASE.disputed_by)]}
            return {"same_event": True, "entities": [], "points": [{"kind": "COMMON", "summary": text, **ids} for text in said]}

        note = "The AI’s summary was left out, because these sentences do not show “Zurich”. Read what they say:"
        for said, left_out, passed in (
            (["The bridge opened to traffic.", "The town of Zurich paid for it."], 1, True),
            (["The town of Zurich paid for it."], 1, False),  # nothing of the AI is left
        ):
            with self.subTest(said=said):
                limiter.reset()
                found = self.validate(FakeClient(compare=compared))[1]["scenarios"]["comparison"]
                self.assertEqual((found["summaries_left_out"], found["passed"]), (left_out, passed), found["levels"])
                self.assertEqual([point["summary"] for point in found["points"]], [*said[:-1], note])
        # The AI writes the note itself. The app did not count it, so it gets no exception.
        points = [{"kind": "COMMON", "summary": text, "a": [], "b": []} for text in (note, "The bridge opened to traffic.")]
        result = {"status": "COMPARED", "same_event": True, "explanation": "", "limitations": [], "points": points}
        self.assertEqual(live.check_comparison(result, CASE, ARTICLES)["summaries_left_out"], 0)


class CitationCheckTests(unittest.TestCase):
    """The checker itself has to notice wrong quotes, or its result means nothing."""

    def setUp(self):
        self.allowed = live.passages({"S1": ARTICLES[0], "S2": ARTICLES[1]})
        self.item = {"url": ARTICLES[0].original_url, "publisher": "Morning", "start": 0, "end": len(OPENED)}

    def ok(self, ref_id="S1-1", text=OPENED, **changes):
        return live.quotes_ok([live.check_quote(self.allowed, ref_id, text, self.item | changes)])

    def test_only_the_exact_passage_passes(self):
        self.assertTrue(self.ok())
        self.assertFalse(self.ok(text=OPENED.replace("40", "41")))
        self.assertFalse(self.ok(text=OPENED[:-5]))
        self.assertFalse(self.ok(ref_id="S1-2"))
        self.assertFalse(self.ok(ref_id="S7-1"))
        self.assertFalse(self.ok(start=1))
        self.assertFalse(self.ok(url=ARTICLES[1].original_url))
        self.assertFalse(self.ok(publisher="Evening"))


class LimitTests(Offline):
    def test_a_rate_limit_or_outage_ends_the_run_at_any_request(self):
        for code in (429, 503):
            for number in (1, 2, 3, 4, 5, 6):
                with self.subTest(code=code, request=number):
                    limiter.reset()
                    client = FakeClient(fail_at=number, code=code)
                    _, summary = self.validate(client)
                    self.assertEqual(len(client.kinds), number)  # not repeated, and nothing after it
                    self.assertEqual(summary["stopped"], f"gemini answered {code}")
                    self.assertFalse(summary["completed"])
                    outcomes = [item["outcome"] for item in summary["scenarios"].values()]
                    failed = {1: 0, 2: 0, 3: 1, 4: 2, 5: 3, 6: 3}[number]
                    self.assertTrue(outcomes[failed].startswith("STOPPED"))
                    self.assertTrue(all(item.startswith("NOT_RUN") for item in outcomes[failed + 1:]))

    def test_an_interrupted_run_can_be_checked_again(self):
        for number, finished in ((1, 0), (3, 1), (4, 2), (5, 3)):
            with self.subTest(request=number):
                limiter.reset()
                folder, summary = self.validate(FakeClient(fail_at=number, code=503))
                self.assertTrue(summary["gemini_log"][-1]["reason"])
                self.assertNotIn("test-key", json.dumps(summary))
                again = live.check_again(folder, CASE, ARTICLES, CONFIRMATION, REPORTS)
                self.assertFalse(again["passed"])
                self.assertEqual([item["passed"] for item in again["scenarios"].values()],
                                 [item["passed"] for item in summary["scenarios"].values()])
                self.assertEqual(sum(bool(item.get("levels")) for item in again["scenarios"].values()), finished)

    def test_other_failures_end_the_run_too(self):
        client = FakeClient(fail_at=1, code=500)
        self.assertEqual(self.validate(client)[1]["stopped"], "gemini request failed (500)")
        self.assertEqual(len(client.kinds), 1)

    def test_an_unusable_answer_is_not_asked_for_again(self):
        client = FakeClient(question=lambda prompt: "nonsense")
        _, summary = self.validate(client)
        self.assertEqual(client.kinds, ["claims", "assess", "question", "compare", "claims", "assess"])
        self.assertFalse(summary["completed"])
        self.assertEqual(summary["scenarios"]["question"]["outcome"], "HTTP_502")

    def test_gemini_limit(self):
        self.assertEqual((live.GEMINI_LIMIT, live.WEB_LIMIT), (6, 20))
        budget, sent = live.Recorder(), []
        for _ in range(6):
            budget.ask(lambda **options: sent.append(1), contents="x")
        for _ in range(2):
            with self.assertRaises(live.Stopped):
                budget.ask(lambda **options: sent.append(1), contents="x")
        self.assertEqual((len(sent), budget.stop_reason), (6, "Gemini budget used"))

    def test_web_requests_are_blocked(self):
        budget = live.Recorder()
        with self.assertRaises(FetchError):
            budget.transport("GET", "https://morning.example/", "192.0.2.1", {}, None)
        self.assertEqual(budget.web, [])

    def test_the_real_gemini_library_sends_a_failed_request_once(self):
        for code in (429, 503):
            with self.subTest(code=code):
                requests = []

                class Handler(BaseHTTPRequestHandler):
                    def do_POST(self):
                        requests.append(self.path)
                        body = json.dumps({"error": {"code": code, "message": "no", "status": "X"}}).encode()
                        self.send_response(code)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)

                    def log_message(self, *args):
                        pass

                server = HTTPServer(("127.0.0.1", 0), Handler)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    address = f"http://127.0.0.1:{server.server_port}"
                    # The network guard is lifted for this server on this computer only.
                    with patch.object(socket.socket, "connect", local_only), patch.dict(os.environ, {"GOOGLE_GEMINI_BASE_URL": address}):
                        _, summary = self.validate(main.genai.Client)
                finally:
                    server.shutdown()
                    server.server_close()
                self.assertEqual(len(requests), 1)
                self.assertEqual(summary["stopped"], f"gemini answered {code}")


_connect = socket.socket.connect


def local_only(self, address):
    if address[0] != "127.0.0.1":
        raise AssertionError(f"network used: {address}")
    return _connect(self, address)


class SafetyTests(Offline):
    def test_runs_never_overwrite_each_other(self):
        first, _ = self.validate(FakeClient())
        before = {path: path.read_bytes() for path in first.iterdir()}
        second, _ = self.validate(FakeClient())
        self.assertNotEqual(first, second)
        self.assertEqual(before, {path: path.read_bytes() for path in first.iterdir()})
        with self.assertRaises(FileExistsError):
            live.write_new(first / "summary.json", {})

    def test_the_application_is_left_unchanged(self):
        genai, providers, folder = main.genai, dict(router._providers), os.environ.get("FACTSHIELD_RAG_DATA")
        self.validate(FakeClient())
        self.assertIs(main.genai, genai)
        self.assertEqual(router._providers, providers)
        self.assertEqual(os.environ.get("FACTSHIELD_RAG_DATA"), folder)

    def test_nothing_runs_without_the_flag_and_a_key(self):
        with (
            patch.object(live, "run", side_effect=AssertionError("started")), contextlib.redirect_stdout(io.StringIO()) as shown,
            patch.object(live, "saved_articles", return_value=ARTICLES), patch.object(live, "CHANDRAYAAN", CASE),
            patch.object(live, "confirmation_set", return_value=(CONFIRMATION, REPORTS)),
        ):
            self.assertEqual(live.command([]), 0)
            self.assertEqual(live.command(["--run"]), 2)
            with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
                self.assertEqual(live.command(["--run-live"]), 2)
        self.assertIn("PLAN ONLY", shown.getvalue())
        self.assertNotIn("test-key", shown.getvalue())

    def test_a_case_that_does_not_fit_the_articles_spends_nothing(self):
        client = FakeClient()
        for change in ({"claim": "Something else"}, {"claimed_by": CASE.claim + " today."}, {"disputed_by": "Not in the article."}):
            with self.subTest(change=change), self.assertRaises(live.NotReady):
                self.validate(client, live.Case(**(vars(CASE) | change)))
        with self.assertRaises(live.NotReady):
            self.validate(client, reports=REPORTS[:2])
        self.assertEqual((client.kinds, list(self.output.iterdir())), ([], []))

    def test_a_changed_saved_text_is_refused(self):
        source = ARTICLES[0].model_dump(mode="json") | {"source_id": "S1", "url": ARTICLES[0].original_url}
        (self.output / "X.json").write_text(json.dumps({"sources": [source], "checked_at": "2026-03-09T00:00:00+00:00"}))
        (self.output / "X-articles.json").write_text(json.dumps({"S1": ARTICLES[0].article_text}))
        self.assertEqual(live.load_article(self.output, "X").article_text, ARTICLES[0].article_text)
        (self.output / "X-articles.json").write_text(json.dumps({"S1": ARTICLES[0].article_text + " More."}))
        with self.assertRaises(live.NotReady):
            live.load_article(self.output, "X")


    def test_only_a_complete_and_unchanged_import_is_used(self):
        def save(name, items):
            (self.output / name).mkdir()
            (self.output / name / "articles.json").write_text(json.dumps([item.model_dump(mode="json") for item in items]))

        self.assertIsNone(live.imported_reports(CONFIRMATION, self.output))
        save("import-1", FULL_REPORTS)
        save("import-2", REPORTS)  # newer, but two of the three are headlines
        self.assertEqual(live.imported_reports(CONFIRMATION, self.output), FULL_REPORTS)
        save("import-3", [FULL_REPORTS[0], FULL_REPORTS[1], FULL_REPORTS[2].model_copy(update={"article_text": "Changed."})])
        with self.assertRaises(live.NotReady):
            live.imported_reports(CONFIRMATION, self.output)


@unittest.skipUnless((live.SAVED_RUN / "T1-articles.json").exists(), "the saved evaluation is not on this computer")
class SavedCaseTests(Offline):
    def test_the_prepared_case_works_on_the_saved_articles(self):
        """Shows that the implementation can carry this case. What Gemini will answer is not known."""
        reports = live.saved_reports()
        launched = next(item.text for item in live.article_sentences("S1", reports[0]) if "Artemis II" in item.text and "launch" in item.text)
        client = FakeClient(live.CHANDRAYAAN, confirmation=live.ARTEMIS, support=(launched, *(item.title for item in reports[1:])))
        _, summary = self.validate(client, live.CHANDRAYAAN, live.saved_articles(), live.ARTEMIS, reports)
        conflict, question, comparison, confirmation = summary["scenarios"].values()
        self.assertEqual((confirmation["outcome"], confirmation["supporting_publishers"]), ("INSUFFICIENT_FULL_ARTICLES: 1 of 3", [["IMDb", "NASA", "Yahoo"]]))
        self.assertEqual(confirmation["app_check"][0], {"required": 3, "passed": False, "full_articles": ["NASA"], "headline_only": ["IMDb", "Yahoo"], "ownership": "NOT_VERIFIED"})
        self.assertTrue(all(item["passed"] for item in (conflict, question, comparison)))
        self.assertTrue(conflict["both_passages_sent"])
        self.assertEqual((conflict["outcome"], conflict["verdict"]), ("CONFLICT_SHOWN", "UNVERIFIED"))
        self.assertEqual(question["outcome"], "ANSWERED_FROM_THE_EXPECTED_PASSAGE")
        self.assertEqual((comparison["outcome"], len(comparison["points"])), ("COMPARED", 1))
        self.assertTrue(all(item["citations_ok"] and item["citations"] for item in summary["scenarios"].values()))
        self.assertEqual((summary["gemini_requests"], summary["web_requests"]), (6, 0))

    @unittest.skipUnless(live.imported_reports(), "the three articles are not on this computer")
    def test_three_imported_articles_can_confirm_the_claim(self):
        """Gemini is faked. It shows that the app and the check accept these articles, not what Gemini will say."""
        reports = live.imported_reports()
        said = [next(item.text for item in live.article_sentences("S1", report) if mark in item.text) for report, mark in zip(reports, (
            "The Artemis II mission carried crew", "the Artemis II mission lifted off", "Nasa launched Artemis II",
        ))]
        client = FakeClient(live.CHANDRAYAAN, confirmation=live.ARTEMIS_FULL, support=said)
        _, summary = self.validate(client, live.CHANDRAYAAN, live.saved_articles(), live.ARTEMIS_FULL, reports)
        confirmation = summary["scenarios"]["confirmation"]
        self.assertEqual((confirmation["outcome"], confirmation["verdict"]), ("THREE_PUBLISHERS_CONFIRM", "SUPPORTED"))
        self.assertTrue(confirmation["app_check"][0]["passed"])
        self.assertTrue(summary["passed"])
        self.assertEqual((summary["gemini_requests"], summary["web_requests"]), (6, 0))

    @unittest.skipUnless((live.EVALUATIONS / LIVE_RUN / "summary.json").exists(), "the live run is not on this computer")
    def test_the_live_run_fails_the_corrected_check(self):
        """All six requests of 27 December 2026 were answered, and two verdicts were still wrong."""
        folder = live.EVALUATIONS / LIVE_RUN
        before = {path: path.read_bytes() for path in folder.iterdir()}
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(live.command(["--check", str(folder)]), 1)
        self.assertEqual(before, {path: path.read_bytes() for path in folder.iterdir()})
        self.assertIn("RESULT: FAIL", shown.getvalue())
        result = live.check_again(folder, live.CHANDRAYAAN, live.saved_articles(), live.ARTEMIS, live.saved_reports())
        self.assertEqual(result["levels"], {"api": True, "schema": True, "provenance": True, "support": False})
        self.assertEqual({name: item["passed"] for name, item in result["scenarios"].items()},
                         {"conflict": False, "question": True, "comparison": False, "confirmation": False})
        self.assertFalse(result["scenarios"]["conflict"]["no_one_sided_verdict"])
        self.assertEqual(len(result["scenarios"]["comparison"]["levels"]["problems"]), 4)


if __name__ == "__main__":
    unittest.main()
