"""Evidence Explorer tests. Gemini and the news feed are always faked."""

from __future__ import annotations

import os
import sys
import unicodedata
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import requests
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import main as backend
from app.evidence.claims import MAX_CLAIMS, extract_claims
from app.evidence.models import Verdict
from app.evidence.assessment import is_forecast, overall_verdict
from app.evidence.service import parse_published_at

BRIDGE = "The Riverton bridge reopened on Monday."
OPENED = "Riverton bridge reopens to traffic on Monday"
CLOSED = "Riverton bridge remains closed, officials confirm"


def article(title, url, snippet="", published="Mon, 14 Dec 2026 09:00:00 GMT"):
    return {
        "title": title, "source": "Example Times", "published_at": published,
        "snippet": snippet, "url": url, "query_used": "riverton bridge",
    }


def found(*articles):
    return {"sources": list(articles), "queries_tried": ["riverton bridge"], "feed_available": True}


def claims_payload(*texts):
    return {"claims": [{"text": text, "excerpt": text} for text in texts]}


def assessment(verdict, *evidence, claim_id="C1", explanation=None):
    ids = " ".join(f"[{source_id}]" for source_id, _, _ in evidence)
    return {
        "claim_id": claim_id, "verdict": verdict,
        "explanation": explanation if explanation is not None else f"Based on the reporting {ids}",
        "evidence": [
            {"source_id": source_id, "stance": stance, "quote": quote}
            for source_id, stance, quote in evidence
        ],
    }


class InvestigateApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(backend.app)
        activity = patch.object(backend, "add_activity")
        self.add_activity = activity.start()
        self.addCleanup(activity.stop)

    def run_case(self, text, claims, search, assessments=None):
        """POST text with a scripted LLM; `search` is one result or a list of them."""
        replies = [claims] if assessments is None else [claims, {"assessments": assessments}]
        search_mock = MagicMock(side_effect=search if isinstance(search, list) else [search])
        with patch.object(backend, "generate_evidence_json", side_effect=replies) as llm, \
                patch.object(backend, "search_google_news", search_mock):
            response = self.client.post("/evidence/investigate", json={"text": text})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(llm.call_count, len(replies))
        return response.json()

    def run_single(self, assessments, *articles):
        return self.run_case(BRIDGE, claims_payload(BRIDGE), found(*articles), assessments)

    def test_supported_claim_keeps_source_provenance(self):
        body = self.run_single(
            [assessment("SUPPORTED", ("E1", "supports", OPENED))],
            article(OPENED, "https://example.com/open"),
        )
        self.assertEqual(body["verdict"], "SUPPORTED")
        claim = body["claims"][0]
        self.assertEqual(claim["verdict"], "SUPPORTED")
        self.assertEqual(claim["evidence"], [{"source_id": "E1", "stance": "supports", "quote": OPENED}])
        source = body["sources"][0]
        self.assertEqual(source["url"], "https://example.com/open")
        self.assertEqual(source["publisher"], "Example Times")
        self.assertEqual(source["published_at"], "2026-12-14T09:00:00+00:00")
        self.assertTrue(source["retrieved_at"])
        self.add_activity.assert_called_once()

    def test_refuted_claim(self):
        body = self.run_single(
            [assessment("REFUTED", ("E1", "contradicts", CLOSED))],
            article(CLOSED, "https://example.com/closed"),
        )
        self.assertEqual(body["verdict"], "REFUTED")
        self.assertEqual(body["claims"][0]["evidence"][0]["stance"], "contradicts")

    def test_misleading_claim_can_have_evidence_on_both_sides(self):
        partial = "Only one lane of the Riverton bridge has reopened"
        body = self.run_single(
            [assessment("MISLEADING", ("E1", "supports", OPENED), ("E2", "contradicts", partial))],
            article(OPENED, "https://example.com/open"),
            article("Bridge update", "https://example.com/partial", snippet=partial),
        )
        self.assertEqual(body["verdict"], "MISLEADING")
        self.assertTrue(body["claims"][0]["conflicting_evidence"])

    def test_unverified_when_evidence_is_only_context(self):
        body = self.run_single(
            [assessment("UNVERIFIED", ("E1", "context", "Riverton bridge history explained"))],
            article("Riverton bridge history explained", "https://example.com/history"),
        )
        self.assertEqual(body["verdict"], "UNVERIFIED")

    def test_no_results_is_unverified_without_an_assessment_call(self):
        body = self.run_case(BRIDGE, claims_payload(BRIDGE), found())
        self.assertEqual(body["verdict"], "UNVERIFIED")
        self.assertEqual(body["search_status"], "NO_MATCHES")
        self.assertEqual(body["sources"], [])

    def test_search_outage_is_not_reported_as_no_matches(self):
        outage = {"sources": [], "queries_tried": ["q"], "feed_available": False}
        body = self.run_case(BRIDGE, claims_payload(BRIDGE), outage)
        self.assertEqual(body["search_status"], "SEARCH_UNAVAILABLE")
        self.assertIn("unavailable", body["claims"][0]["explanation"])

    def test_fabricated_evidence_cannot_carry_a_verdict(self):
        cases = {
            "invented quote": ("E1", "supports", "The mayor cut the ribbon at noon"),
            "unknown source": ("E9", "supports", OPENED),
            "trivially short quote": ("E1", "supports", "Riverton"),
            "invalid stance": ("E1", "proves", OPENED),
        }
        for name, evidence in cases.items():
            with self.subTest(name):
                body = self.run_single(
                    [assessment("SUPPORTED", evidence)], article(OPENED, "https://example.com/open")
                )
                self.assertEqual(body["verdict"], "UNVERIFIED")
                self.assertEqual(body["claims"][0]["evidence"], [])

    def test_cut_down_quote_cannot_reverse_a_headline(self):
        denial = "Officials deny Riverton bridge reopened on Monday"
        body = self.run_single(
            [assessment("SUPPORTED", ("E1", "supports", "Riverton bridge reopened on Monday"))],
            article(denial, "https://example.com/denial"),
        )
        claim = body["claims"][0]
        self.assertEqual(claim["verdict"], "UNVERIFIED")
        self.assertEqual(claim["evidence"], [{"source_id": "E1", "stance": "context", "quote": denial}])

    def test_cut_down_quote_cannot_reverse_a_snippet_sentence(self):
        sentence = "Officials deny that Dr. Smith closed the U.S. bridge."
        body = self.run_single(
            [assessment("SUPPORTED", ("E1", "supports", "Smith closed the U.S. bridge."))],
            article("Bridge update", "https://example.com/a", snippet=f"{sentence} Repairs continue today."),
        )
        claim = body["claims"][0]
        self.assertEqual(claim["verdict"], "UNVERIFIED")
        self.assertEqual(claim["evidence"][0]["quote"], sentence)

    def test_quote_starting_mid_word_is_rejected(self):
        body = self.run_single(
            [assessment("SUPPORTED", ("E1", "supports", "safe bridge repairs"))],
            article("Officials discuss unsafe bridge repairs", "https://example.com/unsafe"),
        )
        self.assertEqual(body["verdict"], "UNVERIFIED")
        self.assertEqual(body["claims"][0]["evidence"], [])

    def test_complete_passages_still_carry_a_verdict(self):
        sentence = "The Riverton bridge is open again."
        cases = {
            "headline without publisher suffix": (OPENED, f"{OPENED} - Example Times", ""),
            "one full snippet sentence": (sentence, "Bridge update", f"Repairs are done. {sentence}"),
            "missing final punctuation": (sentence[:-1], "Bridge update", sentence),
        }
        for name, (quote, title, snippet) in cases.items():
            with self.subTest(name):
                body = self.run_single(
                    [assessment("SUPPORTED", ("E1", "supports", quote))],
                    article(title, "https://example.com/a", snippet=snippet),
                )
                self.assertEqual(body["verdict"], "SUPPORTED")

    def test_unverified_explanation_never_shows_model_prose(self):
        invented = "The bridge actually opened in 1990"
        title = "Riverton bridge history explained"
        cases = {
            "uncited": assessment("UNVERIFIED", explanation=f"{invented}."),
            "cited": assessment("UNVERIFIED", ("E1", "context", title), explanation=f"{invented} [E1]."),
        }
        for name, proposal in cases.items():
            with self.subTest(name):
                claim = self.run_single([proposal], article(title, "https://example.com/a"))["claims"][0]
                self.assertEqual(claim["verdict"], "UNVERIFIED")
                self.assertNotIn(invented, claim["explanation"])
                self.assertTrue(claim["explanation"])

    def test_verdict_must_match_the_direction_of_its_evidence(self):
        body = self.run_single(
            [assessment("REFUTED", ("E1", "supports", OPENED))],
            article(OPENED, "https://example.com/open"),
        )
        self.assertEqual(body["verdict"], "UNVERIFIED")

    def test_conflicting_sources_downgrade_a_one_sided_verdict(self):
        body = self.run_single(
            [assessment("SUPPORTED", ("E1", "supports", OPENED), ("E2", "contradicts", CLOSED))],
            article(OPENED, "https://example.com/open"),
            article(CLOSED, "https://example.com/closed"),
        )
        claim = body["claims"][0]
        self.assertEqual(claim["verdict"], "UNVERIFIED")
        self.assertTrue(claim["conflicting_evidence"])
        self.assertIn("[E1]", claim["explanation"])
        self.assertIn("[E2]", claim["explanation"])

    def test_untraceable_explanation_is_replaced(self):
        for text in ("As reported in [E7], it opened.", "It is well known that it opened."):
            with self.subTest(text):
                body = self.run_single(
                    [assessment("SUPPORTED", ("E1", "supports", OPENED), explanation=text)],
                    article(OPENED, "https://example.com/open"),
                )
                self.assertNotIn(text, body["claims"][0]["explanation"])
                self.assertIn("[E1]", body["claims"][0]["explanation"])

    def test_explanation_shows_only_quoted_evidence(self):
        # From evaluation case E6: true, but not stated by any quoted source.
        outside = "Artemis II was a flyby and did not land astronauts"
        flight = "The Artemis II astronauts have flown around the moon"
        for verdict, stance in (("REFUTED", "contradicts"), ("SUPPORTED", "supports"), ("MISLEADING", "contradicts")):
            with self.subTest(verdict):
                text = "Artemis II astronauts have flown around the moon."
                claim = self.run_case(
                    text, claims_payload(text), found(article(flight, "https://example.com/flight")),
                    [assessment(verdict, ("E1", stance, flight), explanation=f"{outside} [E1].")],
                )["claims"][0]
                self.assertEqual(claim["verdict"], verdict)
                self.assertNotIn(outside, claim["explanation"])
                self.assertIn(flight, claim["explanation"])
                self.assertIn("[E1]", claim["explanation"])

    def test_forecast_cannot_settle_a_claim_about_what_happened(self):
        # The first headline is from evaluation case E3.
        forecasts = [
            "US Federal Reserve Expected to Raise Rates by 25 BPS as Trump Urges Policymakers to Cut",
            "Fed likely to raise rates this week",
            "Why the Fed may raise rates further",
            "Economists forecast a Fed rate rise",
            "ரெப்போ வட்டி விகிதம் உயரும் என எதிர்பார்க்கப்படுகிறது",
        ]
        for headline in forecasts:
            with self.subTest(headline):
                claim = self.run_single(
                    [assessment("REFUTED", ("E1", "contradicts", headline))],
                    article(headline, "https://example.com/forecast"),
                )["claims"][0]
                self.assertEqual(claim["verdict"], "UNVERIFIED")
                self.assertEqual(claim["evidence"][0]["stance"], "context")

    def test_forecast_does_not_weaken_a_report_of_the_event(self):
        forecast = "Fed Expected to Raise Rates by 25 BPS"
        report = "US Fed raises interest rates by 25 basis points and signals two more next year"
        text = "The US Fed cut interest rates."
        claim = self.run_case(
            text, claims_payload(text), found(article(forecast, "https://example.com/forecast"), article(report, "https://example.com/report")),
            [assessment("REFUTED", ("E1", "contradicts", forecast), ("E2", "contradicts", report))],
        )["claims"][0]
        self.assertEqual(claim["verdict"], "REFUTED")
        self.assertEqual([item["stance"] for item in claim["evidence"]], ["context", "contradicts"])
        self.assertNotIn("[E1]", claim["explanation"])

    def test_forecast_can_settle_a_claim_about_a_forecast(self):
        text = "The Fed is expected to raise rates."
        headline = "Fed expected to raise rates next week"
        body = self.run_case(
            text, claims_payload(text), found(article(headline, "https://example.com/a")),
            [assessment("SUPPORTED", ("E1", "supports", headline))],
        )
        self.assertEqual(body["verdict"], "SUPPORTED")

    def test_reports_that_only_look_like_forecasts_still_count(self):
        for headline in (
            "Riverton bridge reopened in May after repairs",
            "Riverton bridge reopens earlier than expected",
            "Will the bridge collapse? Officials put viral claim to rest",
        ):
            with self.subTest(headline):
                self.assertFalse(is_forecast(headline))
                if headline.startswith("Will"):
                    continue  # it says nothing about the claim, so it settles nothing
                body = self.run_single(
                    [assessment("SUPPORTED", ("E1", "supports", headline))],
                    article(headline, "https://example.com/a"),
                )
                self.assertEqual(body["verdict"], "SUPPORTED")

    def test_unusable_or_missing_assessment_is_unverified(self):
        for assessments in ([], [assessment("PROBABLY", ("E1", "supports", OPENED))]):
            with self.subTest(assessments):
                body = self.run_single(assessments, article(OPENED, "https://example.com/open"))
                self.assertEqual(body["verdict"], "UNVERIFIED")

    def test_compound_text_is_split_and_shared_sources_are_deduplicated(self):
        cost = "The repair cost 4 million dollars."
        shared = article(OPENED, "https://example.com/open")
        costs = article("Riverton repair cost 9 million dollars", "https://example.com/cost")
        body = self.run_case(
            f"{BRIDGE} {cost}", claims_payload(BRIDGE, cost), [found(shared), found(shared, costs)],
            [
                assessment("SUPPORTED", ("E1", "supports", OPENED)),
                assessment("REFUTED", ("E2", "contradicts", "Riverton repair cost 9 million dollars"), claim_id="C2"),
            ],
        )
        self.assertEqual([claim["verdict"] for claim in body["claims"]], ["SUPPORTED", "REFUTED"])
        self.assertEqual([source["id"] for source in body["sources"]], ["E1", "E2"])
        self.assertEqual(body["verdict"], "MISLEADING")

    def test_text_without_factual_claims(self):
        with patch.object(backend, "generate_evidence_json", return_value={"claims": []}), \
                patch.object(backend, "search_google_news") as search:
            body = self.client.post("/evidence/investigate", json={"text": "What a lovely day!"}).json()
        search.assert_not_called()
        self.assertEqual((body["verdict"], body["search_status"]), ("UNVERIFIED", "NO_CLAIMS"))

    def test_invalid_input_is_rejected(self):
        for payload in ({}, {"text": "   "}, {"text": "x" * 8001}):
            with self.subTest(list(payload)):
                self.assertEqual(self.client.post("/evidence/investigate", json=payload).status_code, 422)


class GeminiAdapterTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(backend.app)

    def test_missing_api_key_returns_503(self):
        with patch.dict(os.environ):
            os.environ.pop("GEMINI_API_KEY", None)
            response = self.client.post("/evidence/investigate", json={"text": BRIDGE})
        self.assertEqual(response.status_code, 503)

    def test_provider_error_returns_502_without_leaking_details(self):
        gemini = MagicMock()
        gemini.models.generate_content.side_effect = RuntimeError("secret provider detail")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}), \
                patch.object(backend.genai, "Client", return_value=gemini):
            response = self.client.post("/evidence/investigate", json={"text": BRIDGE})
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("secret", response.text)
        gemini.close.assert_called_once()

    def test_reuses_configured_fact_check_model(self):
        gemini = MagicMock()
        gemini.models.generate_content.return_value = SimpleNamespace(text='{"claims": []}')
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}), \
                patch.object(backend.genai, "Client", return_value=gemini):
            self.assertEqual(backend.generate_evidence_json("prompt"), {"claims": []})
        self.assertEqual(
            gemini.models.generate_content.call_args.kwargs["model"], backend.FACTCHECK_MODEL
        )


class ClaimExtractionTests(unittest.TestCase):
    def test_claims_not_found_in_the_submission_are_dropped(self):
        payload = claims_payload(BRIDGE, "The mayor resigned.")
        self.assertEqual([c.text for c in extract_claims(BRIDGE, lambda _: payload)], [BRIDGE])

    def test_unparseable_output_falls_back_to_the_whole_submission(self):
        for payload in (None, [], {"claims": "bad"}, claims_payload("The mayor resigned.")):
            with self.subTest(payload):
                self.assertEqual([c.text for c in extract_claims(BRIDGE, lambda _: payload)], [BRIDGE])

    def extract(self, text, *claims):
        payload = {"claims": [{"text": claim, "excerpt": excerpt} for claim, excerpt in claims]}
        return [claim.text for claim in extract_claims(text, lambda _: payload)]

    def test_dropped_qualifier_is_restored(self):
        cases = [
            # Evaluation case T4: "for the first time" was dropped.
            ("இந்தியா 2026 இல் முதன்முறையாக டி20 உலகக் கோப்பையை வென்றது.", "இந்தியா 2026 இல் டி20 உலகக் கோப்பையை வென்றது."),
            ("India won the T20 World Cup for the first time in 2026.", "India won the T20 World Cup in 2026."),
            ("Only Riverton approved the plan.", "Riverton approved the plan."),
            ("Riverton has never won the cup.", "Riverton has won the cup."),
            ("The mayor did not resign.", "The mayor resigned."),
            ("The mayor didn’t resign.", "The mayor resigned."),
            ("Officials denied the bridge reopened.", "The bridge reopened."),
            ("All schools closed on Monday.", "Schools closed on Monday."),
            ("Riverton won the cup again.", "Riverton won the cup."),
            ("கரூர் மட்டுமே திட்டத்தை ஏற்றது.", "கரூர் திட்டத்தை ஏற்றது."),
            ("கரூர் ஒருபோதும் கோப்பையை வென்றதில்லை.", "கரூர் கோப்பையை வென்றது."),
        ]
        for text, shortened in cases:
            with self.subTest(text):
                self.assertEqual(self.extract(text, (shortened, text)), [text])

    def test_dropped_qualifier_is_restored_when_the_excerpt_is_trimmed_too(self):
        text = "India won the cup in 2026 for the first time."
        self.assertEqual(self.extract(text, ("India won the cup in 2026.", "India won the cup in 2026")), [text])

    def test_reversed_claim_is_replaced_not_kept_beside_the_original(self):
        second = "They had never won it before."
        claims = self.extract(
            f"Riverton won the cup. {second}",
            ("Riverton won the cup.", "Riverton won the cup."), ("Riverton had won the cup before.", second),
        )
        self.assertEqual(claims, ["Riverton won the cup.", f"Riverton won the cup. {second}"])

    def test_only_the_claim_that_lost_the_qualifier_changes(self):
        claims = self.extract(
            "Riverton won its first cup and Dale scored twice.",
            ("Riverton won a cup.", "Riverton won its first cup"), ("Dale scored twice.", "Dale scored twice"),
        )
        self.assertEqual(claims, ["Riverton won its first cup and Dale scored twice.", "Dale scored twice."])

    def test_restored_claim_keeps_its_subject(self):
        cases = [
            # The excerpt alone would not say who won.
            ("Riverton beat Dale and won its first cup.", "won its first cup", "Riverton won a cup.",
             "Riverton beat Dale and won its first cup."),
            # A pronoun needs the sentence that names the person.
            ("The mayor spoke. He never resigned.", "He never resigned.", "The mayor resigned.",
             "The mayor spoke. He never resigned."),
            ("The mayor spoke. He was angry. He never resigned.", "He never resigned.", "The mayor resigned.",
             "The mayor spoke. He was angry. He never resigned."),
            ("முதல்வர் பேசினார். அவர் ஒருபோதும் ராஜினாமா செய்யவில்லை.", "அவர் ஒருபோதும் ராஜினாமா செய்யவில்லை.",
             "முதல்வர் ராஜினாமா செய்தார்.", "முதல்வர் பேசினார். அவர் ஒருபோதும் ராஜினாமா செய்யவில்லை."),
            # An unrelated earlier sentence is not pulled in.
            ("Dale lost. Riverton won its first cup.", "Riverton won its first cup.", "Riverton won a cup.",
             "Riverton won its first cup."),
            # Every sentence the claim came from is kept.
            ("Riverton won its first cup. Only Dale objected.", "Riverton won its first cup. Only Dale objected.",
             "Riverton won a cup and Dale objected.", "Riverton won its first cup. Only Dale objected."),
        ]
        for text, excerpt, shortened, expected in cases:
            with self.subTest(text):
                self.assertEqual(self.extract(text, (shortened, excerpt)), [expected])

    def test_restored_claim_is_what_gets_searched_and_assessed(self):
        text = "Riverton beat Dale and won its first cup."
        replies = [{"claims": [{"text": "Riverton won a cup.", "excerpt": "won its first cup"}]}, {"assessments": []}]
        with patch.object(backend, "generate_evidence_json", side_effect=replies) as llm, \
                patch.object(backend, "search_google_news", return_value=found(article(OPENED, "https://e.com/a"))) as search, \
                patch.object(backend, "add_activity"):
            body = TestClient(backend.app).post("/evidence/investigate", json={"text": text}).json()
        self.assertEqual(search.call_args.args[0], text)
        self.assertIn(text, llm.call_args_list[1].args[0])
        self.assertEqual(body["claims"][0]["text"], text)

    def test_faithful_claims_are_unchanged(self):
        cases = [
            ("India won its first cup.", "India won the cup for the first time."),
            ("முதல்வர் பாலத்தை திறந்தார்.", "பாலத்தை தலைவர் திறந்தார்."),
            (BRIDGE, "The Riverton bridge reopened."),
        ]
        for text, claim in cases:
            with self.subTest(text):
                self.assertEqual(self.extract(text, (claim, text)), [claim])

    def test_claims_are_deduplicated_and_capped(self):
        sentences = [f"Event number {n} happened." for n in range(MAX_CLAIMS + 3)]
        payload = claims_payload(sentences[0], *sentences)
        claims = extract_claims(" ".join(sentences), lambda _: payload)
        self.assertEqual([c.text for c in claims], sentences[:MAX_CLAIMS])


class RuleTests(unittest.TestCase):
    def test_overall_verdict_rules(self):
        s, r, m, u = Verdict.SUPPORTED, Verdict.REFUTED, Verdict.MISLEADING, Verdict.UNVERIFIED
        for verdicts, expected in [
            ([], u), ([s, s], s), ([r, r], r), ([s, r], m), ([s, m], m), ([r, u], m), ([s, u], u),
        ]:
            with self.subTest(verdicts):
                self.assertEqual(overall_verdict(verdicts)[0], expected)

    def test_unusable_dates_are_not_guessed(self):
        for value in (
            None, "", "last week", "Mon, 99 Foo 2026 09:00:00 GMT", "0",
            # Evaluation case Q3: the feed sends the Unix epoch when it has no date.
            "Thu, 01 Jan 1970 00:00:00 GMT", "Thu, 01 Jan 1970 05:30:00 +0530", "Wed, 31 Dec 1969 16:00:00 -0800",
        ):
            with self.subTest(value):
                self.assertIsNone(parse_published_at(value))

    def test_valid_dates_are_converted_to_utc(self):
        for value, expected in {
            "Wed, 23 Dec 2026 08:12:27 GMT": "2026-12-23T08:12:27+00:00",
            "Thu, 24 Dec 2026 02:00:00 +0530": "2026-12-23T20:30:00+00:00",
            "Fri, 02 Jan 1998 10:00:00 GMT": "1998-01-02T10:00:00+00:00",
        }.items():
            with self.subTest(value):
                self.assertEqual(parse_published_at(value), expected)


class NonLatinSearchTests(unittest.TestCase):
    # name: (claim, words expected in the first query, expected news edition)
    CLAIMS = {
        "Tamil": ("தமிழ்நாட்டில் மாட்டிறைச்சி தடை செய்யப்பட்டது.", "மாட்டிறைச்சி தடை", "IN:ta"),
        "Hindi": ("सुप्रीम कोर्ट ने नया कानून रद्द किया।", "नया कानून", "IN:hi"),
        "Russian": ("Центральный банк повысил ключевую ставку.", "ключевую ставку", "RU:ru"),
        "Chinese": ("中国央行宣布下调基准利率。", "中国央行宣布下调基准利率", "CN:zh-Hans"),
        "Japanese": ("日本銀行が金利を引き上げた。", "日本銀行が金利を引き上げた", "JP:ja"),
        "Tamil with an English name": ("NASA நிலவுக்கு புதிய விண்கலத்தை அனுப்பியது", "NASA நிலவுக்கு", "IN:ta"),
        "Script without a known edition": ("ಕರ್ನಾಟಕ ಸರ್ಕಾರ ಹೊಸ ಕಾನೂನು", "ಕರ್ನಾಟಕ ಸರ್ಕಾರ", "IN:en"),
    }

    def test_non_latin_claims_are_searched_with_their_own_words(self):
        feed = (
            "<rss><channel><item><title>Result</title><link>https://example.com/a</link>"
            "</item></channel></rss>"
        ).encode()
        for name, (claim, words, edition) in self.CLAIMS.items():
            with self.subTest(name), patch.object(
                backend.requests, "get", return_value=MagicMock(content=feed)
            ) as get:
                result = backend.search_google_news(claim, 5)
                self.assertTrue(result["feed_available"])
                self.assertEqual(len(result["sources"]), 1)
                params = get.call_args_list[0].kwargs["params"]
                self.assertIn(words, params["q"])
                self.assertEqual(params["ceid"], edition)

    def test_long_unspaced_text_still_produces_a_query(self):
        self.assertTrue(backend.build_fact_check_queries("央行宣布下调基准利率" * 40))

    def test_latin_claims_keep_their_queries_and_editions(self):
        with patch.object(backend.requests, "get", side_effect=OSError) as get:
            backend.search_google_news(BRIDGE, 5)
        self.assertEqual({call.kwargs["params"]["ceid"] for call in get.call_args_list}, {"IN:en", "US:en"})
        self.assertEqual(
            backend.build_fact_check_queries(BRIDGE), ["Riverton bridge reopened Monday", "The Riverton bridge reopened Monday"],
        )

    def test_claim_without_search_terms_is_not_reported_as_an_outage(self):
        with patch.object(backend, "generate_evidence_json", return_value=claims_payload("12 + 34 = 46")), \
                patch.object(backend, "add_activity"), patch.object(backend.requests, "get") as get:
            body = TestClient(backend.app).post(
                "/evidence/investigate", json={"text": "12 + 34 = 46"}
            ).json()
        get.assert_not_called()
        self.assertEqual(body["search_status"], "NO_MATCHES")
        self.assertNotIn("unavailable", body["claims"][0]["explanation"])


def feed_response(*items, status=200, headers=None):
    """A real requests.Response, so status and header handling is exercised."""
    response = requests.Response()
    response.status_code = status
    response.headers.update(headers or {})
    entries = "".join(
        f"<item><title>{title}</title><link>https://example.com/{n}</link><pubDate>{date}</pubDate></item>"
        for n, (title, date) in enumerate(items)
    )
    response._content = f"<rss><channel>{entries}</channel></rss>".encode()
    return response


class NewsFeedTests(unittest.TestCase):
    DATE = "Wed, 23 Dec 2026 08:12:27 GMT"

    def setUp(self):
        for target, name, kwargs in (
            (backend, "_news_cooldown_until", {"new": 0.0}),
            (backend.time, "sleep", {}),
            (backend.requests, "get", {}),
            (backend, "_generate_extra_search_queries", {"return_value": []}),
            (backend, "add_activity", {}),
        ):
            patcher = patch.object(target, name, **kwargs)
            setattr(self, name.strip("_"), patcher.start())
            self.addCleanup(patcher.stop)

    def investigate(self, text=BRIDGE):
        with patch.object(backend, "generate_evidence_json", return_value=claims_payload(text)):
            return TestClient(backend.app).post("/evidence/investigate", json={"text": text}).json()

    def test_short_retry_after_is_respected_and_the_query_retried(self):
        self.get.side_effect = [
            feed_response(status=429, headers={"Retry-After": "3"}), *[feed_response(("Result", self.DATE))] * 9
        ]
        result = backend.search_google_news(BRIDGE, 5)
        self.sleep.assert_called_once_with(3)
        self.assertEqual(len(result["sources"]), 1)

    def test_missing_or_invalid_retry_after_uses_a_default_backoff(self):
        for headers in ({}, {"Retry-After": "soon"}, {"Retry-After": "-5"}):
            with self.subTest(headers):
                self.sleep.reset_mock()
                self.get.side_effect = [feed_response(status=429, headers=headers), *[feed_response()] * 9]
                backend.search_google_news(BRIDGE, 5)
                self.sleep.assert_called_once()
                self.assertGreaterEqual(self.sleep.call_args.args[0], 1)

    def test_long_retry_after_stops_all_requests_until_it_has_passed(self):
        later = format_datetime(datetime.now(timezone.utc) + timedelta(minutes=10), usegmt=True)
        for value in ("600", later):
            with self.subTest(value), patch.object(backend, "_news_cooldown_until", 0.0):
                self.get.reset_mock()
                self.get.side_effect = [feed_response(status=429, headers={"Retry-After": value})]
                self.assertFalse(backend.search_google_news(BRIDGE, 5)["feed_available"])
                self.assertFalse(backend.search_google_news("Another claim entirely", 5)["feed_available"])
                self.assertEqual(self.get.call_count, 1)
                self.sleep.assert_not_called()
                now = backend.time.monotonic()
                self.get.side_effect = [feed_response(("Result", self.DATE))] * 9
                with patch.object(backend.time, "monotonic", return_value=now + 601):
                    self.assertTrue(backend.search_google_news(BRIDGE, 5)["sources"])

    def test_extreme_retry_after_cannot_block_search_for_more_than_an_hour(self):
        for value in ("999999999", "Fri, 31 Dec 9999 23:59:59 GMT"):
            with self.subTest(value), patch.object(backend, "_news_cooldown_until", 0.0):
                self.get.side_effect = [feed_response(status=429, headers={"Retry-After": value})]
                backend.search_google_news(BRIDGE, 5)
                now = backend.time.monotonic()
                self.get.side_effect = [feed_response(("Result", self.DATE))] * 9
                with patch.object(backend.time, "monotonic", return_value=now + 3500):
                    self.assertFalse(backend.search_google_news(BRIDGE, 5)["feed_available"])
                with patch.object(backend.time, "monotonic", return_value=now + 3601):
                    self.assertTrue(backend.search_google_news(BRIDGE, 5)["sources"])

    def test_retry_after_within_an_hour_is_respected_in_full(self):
        self.get.side_effect = [feed_response(status=429, headers={"Retry-After": "1800"})]
        backend.search_google_news(BRIDGE, 5)
        remaining = backend._news_cooldown_until - backend.time.monotonic()
        self.assertAlmostEqual(remaining, 1800, delta=5)

    def test_repeated_429_gives_up_after_one_retry(self):
        self.get.side_effect = [feed_response(status=429)] * 2
        result = backend.search_google_news(BRIDGE, 5)
        self.assertEqual(self.get.call_count, 2)
        self.assertFalse(result["feed_available"])
        self.generate_extra_search_queries.assert_not_called()

    def test_rate_limited_search_is_unavailable_and_has_no_evidence(self):
        self.get.side_effect = [feed_response(status=429, headers={"Retry-After": "600"})]
        for attempt in ("limited", "still cooling down"):
            with self.subTest(attempt):
                body = self.investigate()
                self.assertEqual(body["search_status"], "SEARCH_UNAVAILABLE")
                self.assertEqual((body["verdict"], body["sources"]), ("UNVERIFIED", []))
                self.assertEqual(body["claims"][0]["evidence"], [])
                self.assertIn("unavailable", body["claims"][0]["explanation"])

    def test_partly_failed_search_is_not_reported_as_no_results(self):
        self.get.side_effect = [
            feed_response(), feed_response(), feed_response(status=429, headers={"Retry-After": "600"})
        ]
        self.assertEqual(self.investigate()["search_status"], "SEARCH_UNAVAILABLE")

    def test_successful_empty_search_is_no_matches(self):
        self.get.side_effect = lambda *args, **kwargs: feed_response()
        self.assertEqual(self.investigate()["search_status"], "NO_MATCHES")

    def test_results_found_before_a_rate_limit_are_kept(self):
        self.get.side_effect = [
            feed_response(("Result", self.DATE)), feed_response(status=429, headers={"Retry-After": "600"})
        ]
        self.assertEqual(len(backend.search_google_news(BRIDGE, 5)["sources"]), 1)

    def test_epoch_date_is_never_shown_or_sent_to_gemini(self):
        epoch = "Thu, 01 Jan 1970 00:00:00 GMT"
        self.get.side_effect = lambda *args, **kwargs: feed_response(("Undated", epoch), ("Dated", self.DATE))
        dates = {item["title"]: item["published_at"] for item in backend.search_google_news(BRIDGE, 5)["sources"]}
        self.assertEqual(dates, {"Undated": "", "Dated": self.DATE})
        gemini = MagicMock()
        gemini.models.generate_content.return_value = SimpleNamespace(text="{}")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}), \
                patch.object(backend.genai, "Client", return_value=gemini):
            body = TestClient(backend.app).post("/fact-check", json={"claim": BRIDGE}).json()
        prompt = gemini.models.generate_content.call_args.kwargs["contents"]
        self.assertNotIn("1970", prompt + str(body))
        self.assertIn("Published: Unknown", prompt)

    def test_tamil_query_survives_url_encoding(self):
        self.get.side_effect = lambda *args, **kwargs: feed_response()
        claim = "ரிசர்வ் வங்கி ரெப்போ வட்டி விகிதத்தை உயர்த்தியது"
        backend.search_google_news(unicodedata.normalize("NFD", claim), 5)
        call = self.get.call_args_list[0]
        url = requests.Request("GET", call.args[0], params=call.kwargs["params"]).prepare().url
        self.assertTrue(url.isascii())
        self.assertEqual(parse_qs(urlsplit(url).query)["q"], [claim])

    def test_long_tamil_query_is_not_cut_inside_a_word(self):
        text = "தமிழ்நாட்டுக்கொள்கைவிளக்கக்குறிப்பேட்டுத்திருத்தங்கள் வெளியீடு " * 4
        query = backend.build_fact_check_queries(text)[0]
        self.assertLessEqual(len(query), 100)
        self.assertLessEqual(set(query.split()), set(text.split()))


class ExtraSearchQueryTests(unittest.TestCase):
    def suggest(self, text):
        gemini = MagicMock()
        gemini.models.generate_content.return_value = SimpleNamespace(text=text)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}), \
                patch.object(backend.genai, "Client", return_value=gemini):
            return backend._generate_extra_search_queries("claim", ["tried"], max_queries=2)

    def test_malformed_suggestions_never_become_searches(self):
        # Evaluation cases E4 and E8 searched for "[json", "[json]" and "[".
        good = ["5G virus myth", "கரூர் நூலகம்"]
        listed = '"5G virus myth",\n  "கரூர் நூலகம்"'
        for text in (
            f"[json\n[\n  {listed}\n]", f"[json]\n[\n  {listed}\n]", f"```json\n[{listed}]\n```",
            f"[{listed}", f'{{"queries": [{listed}', f'{{"queries": [{listed}]}}', "- 5G virus myth\n- கரூர் நூலகம்",
        ):
            with self.subTest(text):
                self.assertEqual(self.suggest(text), good)

    def test_unusable_suggestions_are_dropped(self):
        for text in ("", "[json", "[\n]", "{}", "null", '["[", "json", "?"]', '{"queries": null}'):
            with self.subTest(text):
                self.assertEqual(self.suggest(text), [])


class NumberWordQueryTests(unittest.TestCase):
    """Evaluation cases Q3 and E4 searched without "T20" and "5G"."""

    def first(self, claim):
        return backend.build_fact_check_queries(claim)[0]

    def test_evaluation_claims_keep_their_number_words(self):
        self.assertEqual(
            backend.build_fact_check_queries("India has never won the men's T20 World Cup."),
            ["India never won men's T20 World Cup", "World Cup India never won men's T20"],
        )
        self.assertEqual(self.first("5G mobile networks cause COVID-19."), "5G mobile networks cause COVID-19")

    def test_letter_and_digit_terms_are_kept(self):
        for term in (
            "T20", "5G", "4G", "5g", "COVID-19", "covid-19", "COVID19", "H1N1", "G20", "F-16", "MH370",
            "A320neo", "GPT-4o", "Chandrayaan-3", "SM-G991B", "PM2.5", "5G-enabled", "3D",
        ):
            with self.subTest(term):
                self.assertEqual(self.first(f"Experts discussed {term} yesterday."), f"Experts discussed {term} yesterday")

    def test_punctuation_around_terms_is_removed(self):
        self.assertEqual(self.first('Did "T20", (5G) & 4G/COVID-19... really   change India?!'),
                         "Did T20 5G 4G COVID-19 really change India")
        self.assertEqual(self.first("The T20's future and the T20\u2019s sponsors"), "T20 future sponsors")

    def test_counts_dates_and_units_are_still_dropped(self):
        self.assertEqual(
            self.first("On 3 December 2026 the 2nd shop sold 10,000 cups, 50kg sugar and 500g tea at 10am, up 20%"),
            "December shop sold cups sugar tea",
        )
        self.assertEqual(self.first("A 25-year-old singer from the 1990s won 10million rupees"),
                         "year-old singer won million rupees")
        self.assertEqual(self.first("Mid-2024 prices rose sharply"), "Mid prices rose sharply")
        self.assertEqual(self.first("Senate voted 52-to-48 in 2017.It cost 100k 2017It 2017so"), "Senate voted cost")

    def test_links_and_handles_do_not_add_codes(self):
        query = self.first("Bridge reopened https://t.co/a1B2c3 pic.twitter.com/z1Xi4n says @user99x")
        for code in ("a1B2c3", "z1Xi4n", "user99x"):
            self.assertNotIn(code, query)

    def test_number_words_never_push_out_ordinary_words(self):
        query = self.first("India Australia England Pakistan Ireland Scotland T20 5G 4G G20 H1N1")
        self.assertEqual(query, "India Australia England Pakistan Ireland Scotland T20 5G 4G")
        long_words = [letter * 25 for letter in "abcdef"]
        self.assertEqual(self.first(" ".join(long_words) + " T20"), " ".join(long_words) + " T20")
        long_words = [letter * 25 for letter in "abcde"] + ["f" * 30]
        self.assertEqual(self.first(" ".join(long_words) + " T20"), " ".join(long_words))

    def test_non_latin_claims_do_not_gain_a_bare_code_search(self):
        queries = backend.build_fact_check_queries("5G கோபுரங்கள் கொரோனாவை பரப்புகின்றன")
        self.assertEqual(len(queries), 1)
        self.assertNotEqual(queries[0], "5G")


class ExistingFactCheckCompatibilityTests(unittest.TestCase):
    def test_fact_check_response_shape_is_unchanged(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}), \
                patch.object(backend, "search_google_news", return_value=found()):
            response = TestClient(backend.app).post("/fact-check", json={"claim": BRIDGE})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), {
            "claim", "verdict", "headline", "explanation", "key_findings", "sources",
            "search_queries", "search_status", "grounded", "checked_at", "note",
        })


if __name__ == "__main__":
    unittest.main()
