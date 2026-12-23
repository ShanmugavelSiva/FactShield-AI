"""Evidence Explorer tests. Gemini and the news feed are always faked."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import main as backend
from app.evidence.claims import MAX_CLAIMS, extract_claims
from app.evidence.models import Verdict
from app.evidence.assessment import overall_verdict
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
        self.assertIsNone(parse_published_at(""))
        self.assertIsNone(parse_published_at("last week"))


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
