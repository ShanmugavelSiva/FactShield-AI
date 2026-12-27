"""Mistakes of the live run of 27 December 2026, and the rules that prevent them.

Gemini's answers are the saved ones or are made up, and nothing here uses the network. The Tamil
sentences are short quotations from the two articles of that run.
"""

from __future__ import annotations

import json
import sys
import os
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.evidence.assessment import is_about_the_future, is_forecast
from app.evidence.assessment import resolve_assessment
from app.evidence.claims import extract_claims
from app.evidence.language import comparable, languages
from app.evidence.models import EvidenceSource, Stance, Verdict
from app.rag.compare import compare_articles
from app.rag.models import AssessmentStatus, ExtractionStatus, NumberedSentence
from app.rag.ranking import site_of
from app.rag.relevance import cannot_support, days, durations, same_word
from tests.test_assessment import TODAY, FakeGemini, found, hit, run
from tests.test_interactive import article

LAUNCHED = "சந்திரயான் -3 விண்கலம் ஜூலை 14 ஆம் தேதி மதியம் 2:35 மணிக்கு விண்ணில் செலுத்தப்பட்டது."
REACHES = "ஸ்ரீஹரிகோட்டாவில் இருந்து ஏவப்பட்ட சந்திரயான் -3 விண்கலம் நிலவை சென்றடைய 40 நாட்கள் ஆகும்."
ORBIT = "ஆனால், ஜூலை 14ல் ஏவப்பட்ட சந்திரயான்- 3 நிலவின் சுற்றுப்பாதையில் நுழைவதற்கு 40 நாட்கள் ஆகும் என்று இஸ்ரோ தெரிவித்துள்ளது."
PLANNED = "40 நாட்கள் பயணத்திற்கு பிறகு சந்திரயான் -3 நிலவை சென்றடையும்படி திட்டமிடப்பட்டுள்ளது என்று இஸ்ரோ தலைவர் சோம்நாத் அண்மையில் கூறியிருந்தார்."
ENTERED = "5 நாள் பயணத்துக்கு பிறகு ஆக.5-ம் தேதி நிலவின் ஈர்ப்பு விசைப்பகுதிக்குள் சந்திரயான் நுழைந்தது."
WHOLE_TRIP = "தூரத்தை சந்திரயான்-3 விண்கலம் 41 நாட்களில் சென்றடைந்துள்ளது."
NO_ORBITER = "சந்திரயான்-2 இல் இருந்ததைப் போன்று, சந்திரயான் 3 இல் ஆர்பிட்டர் இல்லை."
MODULES = "உந்துவிசை தொகுதி, லேண்டர் மற்றும் ரோவர் தொகுதி மட்டுமே இதில் நிறுவப்பட்டுள்ளன."
SLINGSHOT = "‘ஸ்லிங் ஷாட்’ எனும் கோட்பாட்டையும், புவியின் ஈர்ப்பு விசையையும் பயன்படுத்தி குறைந்த எரிபொருளைக் கொண்டு சந்திரயான் விண்கலத்தை விண்ணில் செலுத்தும் முயற்சியில் இஸ்ரோ இறங்கி உள்ளது."
HINDU_LAUNCH = "ஜூலை 14-ல் தொடங்கிய பயணம்: சந்திரயான்-3 விண்கலம் எல்விஎம்-3 ராக்கெட் மூலம் ஸ்ரீஹரிகோட்டாவில் உள்ள ஏவுதளத்தில் இருந்து கடந்த ஜூலை 14-ம் தேதி விண்ணில் செலுத்தப்பட்டது."
PARTS = "ஏற்கனவே சந்திரயான்-2 விண்கலத்தின் ஆர்பிட்டர், நிலவை சுற்றிவருவதால் இம்முறை விண்கலத்தில் லேண்டர், ரோவர் பாகங்கள் மட்டும் இடம்பெற்றன."
GREETED = "சோம்நாத்துக்கு பிரதமர் வாழ்த்து: இஸ்ரோ தலைவர் எஸ்.சோம்நாத்தை பிரதமர் மோடி தொலைபேசியில் தொடர்புகொண்டு வாழ்த்தினார்."
BBC = " ".join((LAUNCHED, REACHES, ORBIT, SLINGSHOT, PLANNED, NO_ORBITER, MODULES))
HINDU = " ".join((HINDU_LAUNCH, PARTS, ENTERED, WHOLE_TRIP, GREETED))
PAGES = {"bbc": (BBC, "2023-07-12"), "hindu": (HINDU, "2023-08-24")}
LAUNCH_CLAIM = "சந்திரயான்- 3 ஜூலை 14ல் ஏவப்பட்டது"
ORBIT_CLAIM = "சந்திரயான்- 3 நிலவின் சுற்றுப்பாதையில் நுழைவதற்கு 40 நாட்கள் ஆகும்"


def judged(claim, cite, pages, verdict="SUPPORTED", **options):
    return run(FakeGemini(verdict, cite, claims=(claim,)), pages, **options).claims[0]


class LunarOrbitTests(unittest.TestCase):
    """Gemini called the 40 days supported, and left out the report about 5 August."""

    cited = [(REACHES, "supports"), (ORBIT, "supports"), (PLANNED, "supports"), (WHOLE_TRIP, "supports")]

    def test_the_live_answer_no_longer_settles_the_claim(self):
        claim = judged(ORBIT_CLAIM, self.cited, PAGES)
        self.assertEqual(claim.verdict, Verdict.UNVERIFIED)
        self.assertEqual({item.quote: item.stance.value for item in claim.evidence},
                         {REACHES: "context", ORBIT: "supports", PLANNED: "context", WHOLE_TRIP: "context", ENTERED: "context"})
        self.assertIn(ENTERED, claim.explanation)
        shown = next(item for item in claim.evidence if item.quote == ENTERED)
        self.assertEqual((shown.publisher, shown.url, shown.publication_date), ("hindu", "https://hindu.example/a", "2023-08-24"))
        self.assertEqual(HINDU[shown.start:shown.end], ENTERED)
        self.assertFalse(claim.conflicting_evidence, "code cannot say that it is a contradiction")

    def test_the_whole_text_is_not_supported_although_the_launch_is(self):
        raw = {"assessments": [
            {"claim_id": "C1", "verdict": "SUPPORTED", "evidence": [{"id": "S1-1", "stance": "supports"}, {"id": "S2-1", "stance": "supports"}]},
            {"claim_id": "C2", "verdict": "SUPPORTED", "evidence": [{"id": "S1-3", "stance": "supports"}, {"id": "S2-4", "stance": "supports"}]},
        ]}
        report = run(FakeGemini(raw=raw, claims=(LAUNCH_CLAIM, ORBIT_CLAIM)), PAGES)
        self.assertEqual([claim.verdict for claim in report.claims], [Verdict.SUPPORTED, Verdict.UNVERIFIED])
        self.assertEqual((report.claims[0].publishers, report.verdict), (2, Verdict.UNVERIFIED))

    def test_a_contradiction_named_by_gemini_is_a_conflict(self):
        claim = judged(ORBIT_CLAIM, [(ORBIT, "supports"), (ENTERED, "contradicts")], PAGES)
        self.assertEqual((claim.verdict, claim.conflicting_evidence, claim.publishers), (Verdict.UNVERIFIED, True, 2))

    def test_an_estimate_without_a_later_report_is_marked_as_one(self):
        claim = judged(ORBIT_CLAIM, [(ORBIT, "supports")], {"bbc": PAGES["bbc"]})
        self.assertEqual(claim.verdict, Verdict.SUPPORTED)
        self.assertIn("Only a plan or an estimate supports this claim. It does not show what happened.", claim.limitations)


class PlanOrEventTests(unittest.TestCase):
    def test_tamil_and_english_plans(self):
        for text, plan in (
            (PLANNED, True), ("விண்கலம் நாளை ஏவப்படவுள்ளது.", True), ("இஸ்ரோ புதிய விண்கலத்தை நிலவுக்கு அனுப்ப உள்ளது.", True),
            ("தேர்தல் மே மாதம் நடைபெற உள்ளது.", True), (REACHES, True), ("The vote is scheduled for Monday.", True),
            ("The trip will take 40 days.", True), ("NASA aims to land in 2028.", True),
            (LAUNCHED, False), (ENTERED, False), (WHOLE_TRIP, False), ("விண்கலம் திட்டமிட்டபடி தரையிறங்கியது.", False),
            ("லேண்டர் நிலவில் இறங்கி உள்ளது.", False), ("பயணத்துக்கு 40 நாட்கள் ஆனது.", False), ("சாலை 40 மீட்டர் அகலமுள்ளது.", False),
            ("மொத்த உள்ளாட்சி அமைப்புகள் 40.", False), ("The craft landed as planned.", False),
        ):
            self.assertEqual(is_forecast(text), plan, text)
        self.assertTrue(is_about_the_future(ORBIT_CLAIM))

    def test_a_plan_does_not_show_a_completed_event(self):
        for claim, plan, event in (
            ("சந்திரயான்-3 நிலவில் தரையிறங்கியது.", "சந்திரயான்-3 நிலவில் தரையிறங்க திட்டமிடப்பட்டுள்ளது.", "சந்திரயான்-3 நிலவில் வெற்றிகரமாக தரையிறங்கியது."),
            ("The new bridge in Karur opened on Monday.", "The new bridge in Karur is scheduled to open on Monday.", "The new bridge in Karur opened on Monday morning."),
        ):
            self.assertEqual(judged(claim, [(plan, "supports")], {"one": plan}).verdict, Verdict.UNVERIFIED)
            self.assertEqual(judged(claim, [(event, "supports")], {"one": event}).verdict, Verdict.SUPPORTED)


class TimesAndDatesTests(unittest.TestCase):
    claim = "The river bridge in Sampletown opened after 40 days of repair work."
    support = "The river bridge in Sampletown opened after 40 days of repair work, the mayor said."
    other = "The river bridge in Sampletown opened after 22 days of repair work."

    def test_reading_them(self):
        self.assertEqual(durations("forty days, 3 weeks in 2026 years"), {"day": {40.0}, "week": {3.0}})
        self.assertEqual(durations("5 நாள் பயணம், 40 நாட்கள்"), {"day": {5.0, 40.0}})
        self.assertIn((7, 14), days("சந்திரயான்-3 ஜூலை 14 அன்று"))
        self.assertEqual(days("on 5 June 2026"), {(6, 5)})
        for word, other, same in (("நுழைவதற்கு", "நுழைந்தது", True), ("சுற்றுப்பாதையில்", "சுற்றி", False), ("closed", "closing", True),
                                  ("river", "rival", False), ("நிலவை", "moon", False)):
            self.assertEqual(same_word(word, other), same, (word, other))

    def test_a_sentence_with_another_time_or_date_is_not_support(self):
        self.assertEqual(judged(self.claim, [(self.other, "supports")], {"one": self.other}).verdict, Verdict.UNVERIFIED)
        claim, wrong = "The river bridge in Karur opened on 5 June 2026.", "The river bridge in Karur opened on 9 June 2026."
        found_claim = judged(claim, [(wrong, "supports")], {"one": wrong})
        self.assertEqual((found_claim.verdict, found_claim.evidence[0].stance), (Verdict.UNVERIFIED, Stance.CONTEXT))
        right = wrong.replace("9 June", "5 June")
        self.assertEqual(judged(claim, [(right, "supports")], {"one": right}).verdict, Verdict.SUPPORTED)
        self.assertEqual(judged(claim, [(right, "supports")], {"one": right, "two": wrong}).verdict, Verdict.UNVERIFIED)

    def test_left_out_counter_evidence(self):
        cases = (
            (self.other, TODAY, Verdict.UNVERIFIED), (self.other, "2020-01-01", Verdict.SUPPORTED),  # an older report may be outdated
            ("The river bridge in Sampletown did not open after 40 days of repair work.", TODAY, Verdict.UNVERIFIED),
            ("The river bridge in Sampletown is expected to open after 22 days of repair work.", TODAY, Verdict.SUPPORTED),
            ("The river bridge road in Sampletown was flooded for 22 days.", TODAY, Verdict.SUPPORTED),
            ("The market hall in Sampletown opened after 22 days of cleaning.", TODAY, Verdict.SUPPORTED),
        )
        for text, date, verdict in cases:
            claim = judged(self.claim, [(self.support, "supports")], {"one": self.support, "two": (text, date)})
            self.assertEqual(claim.verdict, verdict, text)
            self.assertEqual(text in claim.explanation, verdict is Verdict.UNVERIFIED)


class PartsTests(unittest.TestCase):
    claim = "The northern bridge was closed on Monday and the mayor resigned on Tuesday."
    closed = "The northern bridge was closed on Monday after cracks were found."
    resigned = "The mayor resigned on Tuesday evening."

    def test_one_part_does_not_prove_the_whole(self):
        claim = judged(self.claim, [(self.closed, "supports")], {"one": f"{self.closed} {self.resigned}"})
        self.assertEqual(claim.verdict, Verdict.UNVERIFIED)
        self.assertIn('They do not address "the mayor resigned on Tuesday"', claim.explanation)
        both = judged(self.claim, [(self.closed, "supports"), (self.resigned, "supports")], {"one": f"{self.closed} {self.resigned}"})
        self.assertEqual(both.verdict, Verdict.SUPPORTED)

    def test_a_list_of_names_is_not_two_statements(self):
        text = "India and Sri Lanka signed a fishing treaty in Colombo."
        self.assertEqual(judged(text, [(text, "supports")], {"one": text}).verdict, Verdict.SUPPORTED)

    def test_a_lost_figure_is_restored(self):
        text = "The library in Karur bought 312 chairs."
        claims = extract_claims(text, lambda prompt: {"claims": [{"text": "The library in Karur bought chairs.", "excerpt": text}]})
        self.assertEqual([claim.text for claim in claims], [text])


class RelatedSentenceTests(unittest.TestCase):
    def test_a_general_remark_is_not_support(self):
        claim = "NASA launched the Artemis II mission around the Moon in 2026."
        remark = "2026 was a historic year for NASA."
        event = "The Artemis II mission carried crew around the Moon, NASA said."
        self.assertEqual(judged(claim, [(remark, "supports")], {"one": remark}).verdict, Verdict.UNVERIFIED)
        self.assertEqual(judged(claim, [(event, "supports")], {"one": event}).verdict, Verdict.SUPPORTED)


class IncompleteAnswerTests(unittest.TestCase):
    text = "The northern bridge was closed on Monday."

    def claim(self, *assessments):
        return run(FakeGemini(raw={"assessments": list(assessments)}, claims=(self.text,)), {"one": self.text}).claims[0]

    def test_missing_fields_never_support(self):
        for item in ({"claim_id": "C1"}, {"claim_id": "C1", "verdict": "SUPPORTED"}, {"claim_id": "C1", "verdict": "SUPPORTED", "evidence": "S1-1"},
                     {"claim_id": "C1", "verdict": "SUPPORTED", "evidence": [{"id": "S1-1"}, None, 5, {"id": ["S1-1"], "stance": {}}]},
                     {"claim_id": "C1", "evidence": [{"id": "S1-1", "stance": "supports"}]}):
            self.assertEqual(self.claim(item).verdict, Verdict.UNVERIFIED, item)
        self.assertEqual(self.claim({"verdict": "SUPPORTED"}).assessment_status, AssessmentStatus.INVALID_ANSWER)

    def test_two_answers_for_one_claim_are_not_chosen_from(self):
        yes = {"claim_id": "C1", "verdict": "SUPPORTED", "evidence": [{"id": "S1-1", "stance": "supports"}]}
        no = {"claim_id": "C1", "verdict": "REFUTED", "evidence": [{"id": "S1-1", "stance": "contradicts"}]}
        for pair in ((yes, no), (no, yes)):
            self.assertEqual(self.claim(*pair).verdict, Verdict.UNVERIFIED)
        self.assertEqual(self.claim(yes, yes).verdict, Verdict.SUPPORTED)


class ThreePublisherTests(unittest.TestCase):
    claim = "The bridge over the northern river was closed on Monday."
    texts = (
        "The bridge over the northern river was closed on Monday after engineers found cracks.",
        "Cracks forced the council to shut the northern river bridge on Monday, engineers told reporters.",
        "Traffic was sent south on Monday when the northern river bridge was closed, police said.",
    )

    def check(self, items, headlines=()):
        """`items` are (address, publisher, text). A text of None leaves only the headline."""
        search = found(*(
            {"url": url, "title": headlines[number] if headlines else f"Report {number}", "source": publisher, "published_at": None}
            for number, (url, publisher, _) in enumerate(items)
        ))
        raw = {"assessments": [{"claim_id": "C1", "verdict": "SUPPORTED", "evidence": [
            {"id": f"S{number}-{1 if text else 0}", "stance": "supports"} for number, (_, _, text) in enumerate(items, start=1)]}]}
        from tests import test_assessment as base
        ingestor = base.FakeIngestor({url: (text, TODAY) for url, _, text in items if text})
        report = base.Investigator(
            lambda query, limit: search, FakeGemini(raw=raw, claims=(self.claim,)), ingestor, base.HybridRetriever(base.EvidenceStore()),
        ).investigate(self.claim)
        return report.claims[0]

    def test_three_full_articles_pass(self):
        claim = self.check([(f"https://{name}.example/a", name, text) for name, text in zip(("one", "two", "three"), self.texts)])
        self.assertEqual((claim.verdict, claim.publisher_check.passed, claim.publisher_check.full_articles), (Verdict.SUPPORTED, True, ["one", "two", "three"]))
        self.assertFalse([note for note in claim.limitations if "Fewer than" in note])

    def test_headlines_do_not_count(self):
        # The situation of the live run: NASA in full, IMDb and Yahoo by headline.
        claim = self.check(
            [("https://nasa.example/a", "NASA", self.texts[0]), ("https://imdb.example/a", "IMDb", None), ("https://yahoo.example/a", "Yahoo", None)],
            ("Report", "Northern river bridge closed on Monday", "Bridge over northern river closed Monday"),
        )
        check = claim.publisher_check
        self.assertEqual((check.passed, check.full_articles, check.headline_only), (False, ["NASA"], ["IMDb", "Yahoo"]))
        self.assertIn("Fewer than 3 publishers settle this claim with a full article: 1 (NASA). Headlines do not count: IMDb, Yahoo.", claim.limitations)

    def test_editions_pages_and_copies_are_one_publisher(self):
        same_site = [("https://one.example/a", "One", self.texts[0]), ("https://tamil.one.example/b", "Another name", self.texts[1]), ("https://three.example/a", "Three", self.texts[2])]
        self.assertEqual(self.check(same_site).publisher_check.full_articles, ["One", "Three"])
        same_name = [("https://one.example/a", "BBC", self.texts[0]), ("https://two.example/b", "BBC News தமிழ்", self.texts[1]), ("https://three.example/a", "Three", self.texts[2])]
        self.assertEqual(self.check(same_name).publisher_check.full_articles, ["BBC", "Three"])
        filler = " Officials said that repairs would take about six weeks and that buses would use the southern road. Local traders asked the council for help because fewer visitors now reach the market."
        copies = [(f"https://{name}.example/a", name, self.texts[0] + filler + f" Page {name}.") for name in ("one", "two", "three")]
        check = self.check(copies).publisher_check
        self.assertEqual((check.passed, len(check.full_articles)), (False, 1))

    def test_a_full_article_that_only_gives_context_does_not_count(self):
        unrelated = "The council meets every second Tuesday in the old town hall near the market."
        items = [(f"https://{name}.example/a", name, text) for name, text in zip(("one", "two", "three"), (*self.texts[:2], unrelated))]
        self.assertEqual(self.check(items).publisher_check.full_articles, ["one", "two"])

    def test_site_names(self):
        for url, site in (("https://www.bbc.com/tamil", "bbc.com"), ("https://news.example.co.in/a", "example.co.in"), ("https://a.b.example/x", "b.example"), ("not a url", "")):
            self.assertEqual(site_of(url), site)

    def test_an_unsettled_claim_has_no_check(self):
        self.assertIsNone(judged(self.claim, [], {"one": self.texts[0]}, "UNVERIFIED").publisher_check)


class ComparisonWordingTests(unittest.TestCase):
    bbc = article("https://bbc.example/a", BBC, "BBC News தமிழ்", "2023-07-12", "சந்திரயான்-3 பயணம்")
    hindu = article("https://hindu.example/a", HINDU, "Hindu Tamil Thisai", "2023-08-24", "சந்திரயான்-3 வெற்றி")

    def point(self, kind, summary, a=(), b=(), left=None, right=None, **more):
        reply = {"same_event": True, "points": [{"kind": kind, "summary": summary, "a": list(a), "b": list(b)}], **more}
        self.result = compare_articles(left or self.bbc, right or self.hindu, lambda prompt: json.loads(json.dumps(reply)))
        return self.result.points[0] if self.result.points else None

    def left_out(self, point, reason):
        self.assertIn("summary was left out", point.summary)
        self.assertIn(reason, point.summary)
        self.assertTrue(any("said more than the cited sentences" in note for note in self.result.limitations))

    def test_an_incomplete_list_is_not_accepted(self):
        # A-7 is MODULES: propulsion module, lander and rover.
        point = self.point("COMMON", "Chandrayaan-3 carries only a lander and a rover.", ["A-6", "A-7"], ["B-2"])
        self.left_out(point, "list is complete")
        self.assertEqual([item.text for item in point.a + point.b], [NO_ORBITER, MODULES, PARTS])
        full = self.point("ONLY_A", "It carries only a propulsion module, a lander and a rover.", ["A-7"])
        self.assertIn("propulsion module", full.summary)

    def test_a_title_is_not_an_action(self):
        self.left_out(self.point("COMMON", "ISRO Chairman S. Somanath leads the mission.", ["A-5"], ["B-5"]), "who leads")
        self.assertIn("chairman", self.point("COMMON", "S. Somanath is chairman of ISRO.", ["A-5"], ["B-5"]).summary)

    def test_a_place_must_be_in_the_sentences(self):
        # The next sentence has both the place and the spacecraft, so it is cited as well.
        point = self.point("COMMON", "Chandrayaan-3 was launched on July 14 from Sriharikota.", ["A-1"], ["B-1"])
        self.assertEqual(([item.text for item in point.a], point.summary), ([LAUNCHED, REACHES], "Chandrayaan-3 was launched on July 14 from Sriharikota."))
        self.left_out(self.point("ONLY_A", "Chandrayaan-3 has no orbiter and left from Sriharikota.", ["A-6"]), "“Sriharikota”")

    def test_valid_tamil_points_stay(self):
        point = self.point("ONLY_A", "ISRO uses the slingshot method to save fuel.", ["A-4"])
        self.assertEqual((point.summary, point.a[0].text), ("ISRO uses the slingshot method to save fuel.", SLINGSHOT))
        self.assertIsNone(self.point("ONLY_A", "The orbiter of Chandrayaan-2 is in use.", ["A-1"], right=article("https://x.example/a", f"{LAUNCHED} {GREETED}")))

    def test_points_without_a_summary_can_be_told_apart(self):
        reply = {"points": [{"kind": "COMMON", "summary": f"Somanath leads the mission, part {word}.", "a": ["A-5"], "b": ["B-5"]} for word in ("one", "two", "three")]}
        points = compare_articles(self.bbc, self.hindu, lambda prompt: reply).points
        self.assertEqual(len({point.summary for point in points}), 3)  # the page uses the summary as a key

    def test_english_articles(self):
        left = article("https://a.example/1", "Officials spoke on Monday. The council closed the bridge in Karur. Mayor Anand Kumar visited Salem.", "A Times")
        right = article("https://b.example/1", "The bridge was closed by the council. Repairs start soon.", "B Post")
        point = self.point("COMMON", "The council closed the bridge.", ["A-2"], ["B-1"], left, right)
        self.assertEqual(point.summary, "The council closed the bridge.")
        self.left_out(self.point("ONLY_A", "Anand Kumar closed the bridge in Karur.", ["A-2"], (), left, right), "“Anand”")
        self.assertIn("Officials", self.point("ONLY_A", "Officials closed the bridge in Karur.", ["A-2"], (), left, right).summary)

    def test_a_spacecraft_is_not_an_organization(self):
        self.point("COMMON", "Both.", ["A-1"], ["B-1"], entities=[
            {"name": "சந்திரயான்-3", "kind": "organization"}, {"name": "இஸ்ரோ", "kind": "organization"}, {"name": "ஸ்ரீஹரிகோட்டா", "kind": "place"}])
        self.assertEqual([item.kind for item in self.result.entities], ["object", "organization", "place"])


class LanguageTests(unittest.TestCase):
    """Only the AI has read a sentence in another language, so it cannot make a result stronger."""

    tamil_claim, english_claim = "கரூர் பாலம் திங்கள்கிழமை மூடப்பட்டது.", "The bridge in Karur was closed on Monday."
    tamil = "கரூர் பாலம் விரிசல் காரணமாக திங்கள்கிழமை மூடப்பட்டது."
    english = "The bridge in Karur was closed on Monday after cracks were found."
    english_no = "The bridge in Karur stayed open on Monday, the council said."

    def test_recognition(self):
        for text, expected in (
            (self.tamil, {"tamil"}), (self.english, {"english"}), ("India beat Australia", {"english"}), ("क्या यह सच है?", {"devanagari"}),
            ("NASA கூறியது: the bridge was closed பாலம் மூடப்பட்டது", {"english", "tamil"}), ("NASA அனுப்பிய விண்கலம் நிலவை சென்றடைந்தது.", {"tamil"}),
            ("Le pont de Karur est fermé dans la ville pour les travaux", {"other latin"}), ("Karur paalam vandhu Monday close aana maari irukku", {"other latin"}),
        ):
            self.assertEqual(languages(text), expected, text)
        for broken in (None, 5, "", "   ", "12:30, 40%", "\ud800", "\x00\u200b", ["The"], b"The"):
            self.assertEqual(languages(broken), frozenset(), repr(broken))
            self.assertFalse(comparable(broken, broken))

    def test_the_four_combinations(self):
        for claim, sentence, verdict in (
            (self.tamil_claim, self.tamil, Verdict.SUPPORTED), (self.english_claim, self.english, Verdict.SUPPORTED),
            (self.tamil_claim, self.english, Verdict.UNVERIFIED), (self.english_claim, self.tamil, Verdict.UNVERIFIED),
        ):
            for proposed, stance in (("SUPPORTED", "supports"), ("REFUTED", "contradicts"), ("MISLEADING", "contradicts")):
                result = judged(claim, [(sentence, stance)], {"one": sentence}, proposed)
                self.assertEqual(result.verdict, Verdict(proposed) if verdict is Verdict.SUPPORTED else verdict, (claim, proposed))
                item = result.evidence[0]
                self.assertEqual((item.quote, item.evidence_id, item.publisher, item.url), (sentence, "S1-1", "one", "https://one.example/a"))
                if verdict is Verdict.UNVERIFIED:
                    self.assertEqual((item.stance, result.publishers, result.publisher_check), (Stance.CONTEXT, 0, None))
                    self.assertIn("could not be checked independently", result.explanation)
                    self.assertNotIn("retrieved sentences do not settle", result.explanation, "it is not called irrelevant")

    def test_another_language_can_only_weaken_a_result(self):
        pages = {"one": self.english, "two": self.tamil}
        agrees = judged(self.english_claim, [(self.english, "supports"), (self.tamil, "supports")], pages)
        self.assertEqual((agrees.verdict, agrees.publishers, agrees.publisher_check.full_articles), (Verdict.SUPPORTED, 1, ["one"]))
        self.assertTrue(any(note.startswith("S2: in another language") for note in agrees.limitations))
        differs = judged(self.english_claim, [(self.english, "supports"), (self.tamil, "contradicts")], pages)
        self.assertEqual((differs.verdict, differs.conflicting_evidence), (Verdict.UNVERIFIED, True))

    def test_a_claim_settled_elsewhere_does_not_lift_the_whole_text(self):
        raw = {"assessments": [
            {"claim_id": "C1", "verdict": "SUPPORTED", "evidence": [{"id": "S1-1", "stance": "supports"}]},
            {"claim_id": "C2", "verdict": "SUPPORTED", "evidence": [{"id": "S2-1", "stance": "supports"}]},
        ]}
        report = run(FakeGemini(raw=raw, claims=(self.english_claim, "The mayor of Karur resigned on Tuesday.")),
                     {"one": self.english, "two": "கரூர் மேயர் செவ்வாய்க்கிழமை பதவி விலகினார்."})
        self.assertEqual([claim.verdict for claim in report.claims], [Verdict.SUPPORTED, Verdict.UNVERIFIED])
        self.assertEqual(report.verdict, Verdict.UNVERIFIED)

    def test_a_mixed_article_and_a_mixed_claim(self):
        page = f"{self.tamil} {self.english}"
        both = judged(self.english_claim, [(self.tamil, "supports"), (self.english, "supports")], {"one": page})
        self.assertEqual((both.verdict, [item.stance.value for item in both.evidence]), (Verdict.SUPPORTED, ["context", "supports"]))
        claim = "The bridge in Karur was closed on Monday and மேயர் செவ்வாய்க்கிழமை பதவி விலகினார்."
        self.assertEqual(judged(claim, [(self.english, "supports")], {"one": self.english}).verdict, Verdict.UNVERIFIED)

    def test_a_translated_claim_is_replaced_by_the_submission(self):
        claims = extract_claims(self.tamil_claim, lambda prompt: {"claims": [{"text": self.english_claim, "excerpt": self.tamil_claim}]})
        self.assertEqual([claim.text for claim in claims], [self.tamil_claim])

    def test_a_translation_sent_as_a_quote_is_not_evidence(self):
        raw = {"assessments": [{"claim_id": "C1", "verdict": "SUPPORTED", "evidence": [
            {"id": "S1-1", "stance": "supports", "quote": self.tamil_claim, "translation": self.tamil_claim}]}]}
        claim = run(FakeGemini(raw=raw, claims=(self.tamil_claim,)), {"one": self.english}).claims[0]
        self.assertEqual((claim.verdict, claim.evidence[0].quote), (Verdict.UNVERIFIED, self.english))

    def test_the_older_check_follows_the_same_rule(self):
        for claim, verdict in ((self.english_claim, Verdict.SUPPORTED), (self.tamil_claim, Verdict.UNVERIFIED)):
            source = EvidenceSource(id="E1", title=self.english, publisher="one", url="https://one.example/a", published_at=None, snippet="", retrieved_at="2026-12-27T00:00:00+00:00", query_used="q")
            raw = {"verdict": "SUPPORTED", "evidence": [{"source_id": "E1", "stance": "supports", "quote": self.english}]}
            found_verdict, explanation, _, _ = resolve_assessment(raw, {"E1": source}, claim)
            self.assertEqual((found_verdict, "another language" in explanation), (verdict, verdict is Verdict.UNVERIFIED))

    def test_a_duration_of_something_else_is_no_support(self):
        claim = "The river ferry reached Sampletown in 40 days."
        for text, refused in (("The river ferry was repaired in 40 days.", True), ("The ferry reached Sampletown after 40 days on the river.", False)):
            item = NumberedSentence(evidence_id="S1-1", source_id="S1", kind="ARTICLE_SENTENCE", text=text)
            self.assertEqual(cannot_support(claim, item, "Ferry news"), refused, text)


class FactCheckLanguageTests(unittest.TestCase):
    """The older /fact-check route, where Gemini itself proposes the verdict."""

    CLAIM = "The river bridge in Sampletown opened to traffic on Monday."
    TAMIL = "சாம்பிள்டவுன் ஆற்றுப் பாலம் திங்கட்கிழமை போக்குவரத்துக்குத் திறக்கப்பட்டது"

    def check(self, claim, *titles, verdict="TRUE"):
        from app import main
        sources = [
            {"url": f"https://site{number}.example/a", "title": title, "source": f"Site {number}", "published_at": "", "snippet": ""}
            for number, title in enumerate(titles)
        ]
        found = {"sources": sources, "queries_tried": ["q"], "feed_available": True, "feed_errors": []}
        answer = json.dumps({"verdict": verdict, "headline": "Checked", "explanation": "See the results.", "key_findings": ["A"], "evidence": [
            {"result": number, "stance": "contradicts" if verdict == "FALSE" else "supports", "quote": title} for number, title in enumerate(titles, 1)
        ]})
        with patch.dict(os.environ, {"GEMINI_API_KEY": "x"}), patch.object(main, "_gemini_client") as client, \
                patch.object(main, "add_activity"), patch.object(main, "search_google_news", return_value=found):
            client.return_value.models.generate_content.return_value.text = answer
            return main.generate_fact_check(claim)

    def test_results_in_another_language_only_settle_nothing(self):
        for claim, title in ((self.CLAIM, self.TAMIL), (self.TAMIL, self.CLAIM)):
            for verdict in ("TRUE", "FALSE", "MISLEADING"):
                with self.subTest(claim=claim, verdict=verdict):
                    result = self.check(claim, title, verdict=verdict)
                    self.assertEqual((result["verdict"], result["key_findings"]), ("UNVERIFIED", []))
                    self.assertIn("another language", result["explanation"])
                    self.assertEqual(result["sources"][0]["title"], title)

    def test_one_result_in_the_language_of_the_claim_is_enough(self):
        self.assertEqual(self.check(self.CLAIM, self.CLAIM, self.TAMIL)["verdict"], "TRUE")
        self.assertEqual(self.check(self.TAMIL, self.TAMIL)["verdict"], "TRUE")


class OmittedPassageTests(unittest.TestCase):
    def check(self, claim, cited, omitted, verdict="SUPPORTED", date=TODAY, same_article=False):
        stance = "supports" if verdict == "SUPPORTED" else "contradicts"
        pages = {"one": f"{cited} {omitted}"} if same_article else {"one": cited, "two": (omitted, date)}
        return judged(claim, [(cited, stance)], pages, verdict)

    def test_other_figures_places_and_denials(self):
        flood = "The flood in Karur killed 14 people on Monday."
        for claim, omitted, verdict in (
            (flood, "The flood in Karur killed 40 people on Monday, officials said.", Verdict.UNVERIFIED),
            (flood, "The flood in Karur killed 14 people on Monday, officials said.", Verdict.SUPPORTED),
            (flood, "Earlier, officials said the flood in Karur killed 9 people on Monday.", Verdict.SUPPORTED),
            (flood, "The flood in Karur did not kill 14 people on Monday, officials said.", Verdict.UNVERIFIED),
            (flood, "The flood killed 40 people on Monday in the northern district.", Verdict.SUPPORTED),  # it may be another flood
            ("The minister Anand Kumar opened the new hospital in Karur.", "The minister Anand Kumar opened the new hospital in Salem.", Verdict.UNVERIFIED),
            ("The minister Anand Kumar opened the hospital in 2026.", "The minister Anand Kumar did not open the hospital in 2019.", Verdict.SUPPORTED),
            ("கரூர் வெள்ளத்தில் 14 பேர் உயிரிழந்தனர்.", "கரூர் வெள்ளத்தில் 40 பேர் உயிரிழந்தனர் என்று அதிகாரிகள் கூறினர்.", Verdict.UNVERIFIED),
            ("கரூர் வெள்ளத்தில் 14 பேர் உயிரிழந்தனர்.", "சேலம் சந்தையில் 40 பேர் கடை வைத்துள்ளனர்.", Verdict.SUPPORTED),
        ):
            for same_article in (False, True):
                result = self.check(claim, claim, omitted, same_article=same_article)
                self.assertEqual(result.verdict, verdict, (omitted, same_article))
                if verdict is Verdict.UNVERIFIED:
                    shown = next(item for item in result.evidence if item.quote == omitted)
                    self.assertEqual((shown.stance, result.conflicting_evidence), (Stance.CONTEXT, False))

    def test_a_refuted_claim_is_protected_too(self):
        claim, no = "The council of Karur closed the northern bridge on Monday.", "The council of Karur did not close the northern bridge on Monday."
        self.assertEqual(self.check(claim, no, "The weather was dry.", "REFUTED").verdict, Verdict.REFUTED)
        result = self.check(claim, no, "The council of Karur closed the northern bridge on Monday, police said.", "REFUTED")
        self.assertEqual(result.verdict, Verdict.UNVERIFIED)
        self.assertIn("Some sentences contradict this claim", result.explanation)

    def test_stages_of_one_story(self):
        for claim, sentence, verdict in (
            ("Chandrayaan-3 landed on the Moon.", "Chandrayaan-3 entered the orbit of the Moon.", Verdict.UNVERIFIED),
            ("சந்திரயான்-3 நிலவில் தரையிறங்கியது.", "சந்திரயான்-3 நிலவின் சுற்றுப்பாதையில் நுழைந்தது.", Verdict.UNVERIFIED),
            ("Chandrayaan-3 landed on the Moon.", "Chandrayaan-3 made a soft landing on the Moon.", Verdict.SUPPORTED),
            ("Chandrayaan-3 landed on the Moon.", "Chandrayaan-2 landed on the Moon.", Verdict.UNVERIFIED),
            ("The former mayor of Karur was convicted.", "The former mayor of Karur was arrested.", Verdict.UNVERIFIED),
            ("The council completed the bridge in Karur.", "The council approved the bridge in Karur.", Verdict.UNVERIFIED),
            ("The Prime Minister arrived in Delhi.", "The Prime Minister landed in Delhi.", Verdict.SUPPORTED),
        ):
            self.assertEqual(judged(claim, [(sentence, "supports")], {"one": sentence}).verdict, verdict, sentence)

    def test_a_similar_sentence_without_the_name_is_not_held_against_a_claim(self):
        # From the BBC article: this one is about Chandrayaan-2, which only the text before it says.
        other = "ஏழு நாட்கள் நிலவை நோக்கி நேரடியாக பயணித்து, 30 வது நாள் அதாவது ஆகஸ்ட் 20 ஆம் தேதி நிலவின் சுற்றுப்பாதையில் நுழைந்தது."
        self.assertEqual(judged(ORBIT_CLAIM, [(ORBIT, "supports")], {"bbc": f"{ORBIT} {other}"}).verdict, Verdict.SUPPORTED)


class SummaryDetailTests(unittest.TestCase):
    left = "Finance Minister Anand Kumar approved 40 crore for the Karur bridge on 5 June. Traffic did not stop. The old bridge closed after the flood."
    right = "Work on the bridge begins soon. Engineers praised the plan."

    def summary(self, text, *ids, kind="ONLY_A", left=None):
        reply = {"points": [{"kind": kind, "summary": text, "a": list(ids), "b": []}]}
        points = compare_articles(
            article("https://a.example/1", left or self.left, "A Times"), article("https://b.example/1", self.right, "B Post"), lambda prompt: reply,
        ).points
        self.assertEqual([item.ref_id for item in points[0].a], list(ids))
        return points[0].summary

    def test_every_kind_of_detail(self):
        for text, ids, reason in (
            ("The Chief Minister approved the Karur bridge.", ["A-1"], "a chief minister"),
            ("Anand Kumar approved the bridge on 9 June.", ["A-1"], None), ("Anand Kumar approved the Karur bridge in July.", ["A-1"], "that date"),
            ("The bridge closed after the flood.", ["A-3"], ""), ("The bridge closed after the flood in Karur.", ["A-2", "A-3"], "“Karur”"),
            ("The bridge closed because of the flood.", ["A-3"], "a cause"),
            ("All traffic went on.", ["A-2"], "the word “all”"), ("Traffic never stopped.", ["A-2"], "the word “never”"),
            ("The bridge was the first in Karur.", ["A-1"], "the word “first”"), ("Traffic did stop.", ["A-2"], "without the denial"),
            ("The bridge did not close after the flood.", ["A-3"], "a denial"), ("Anand Kumar is responsible for the Karur bridge.", ["A-1"], "who owns or is responsible"),
            ("The cost of the bridge rose to 40 crore.", ["A-1"], "an increase"), ("Anand Kumar was arrested over the Karur bridge.", ["A-1"], "an arrest"),
            ("The minister met Priya Raman about the Karur bridge.", ["A-1"], "“Priya”"),
            ("Residents demanded cheaper bus tickets and longer market hours.", ["A-3"], "most of what it says"),
        ):
            with self.subTest(text):
                if reason is None:
                    reply = {"points": [{"kind": "ONLY_A", "summary": text, "a": ids, "b": []}]}
                    result = compare_articles(article("https://a.example/1", self.left), article("https://b.example/1", self.right), lambda prompt: reply)
                    self.assertEqual(result.points, [], "a figure that is in no cited sentence removes the point, as before")
                elif reason == "":
                    self.assertEqual(self.summary(text, *ids), text)
                else:
                    self.assertIn(reason, self.summary(text, *ids))

    def test_true_summaries_stay(self):
        for text, ids in (
            ("Finance Minister Anand Kumar approved 40 crore for the Karur bridge.", ["A-1"]), ("Traffic did not stop.", ["A-2"]),
            ("On 5 June the minister approved money for the bridge.", ["A-1"]), ("Article A reports that the old bridge closed.", ["A-3"]),
        ):
            self.assertEqual(self.summary(text, *ids), text)
        tamil = "நிதி அமைச்சர் ஆனந்த் குமார் ஜூன் 5 அன்று கரூர் பாலத்துக்கு 40 கோடி ரூபாய் ஒதுக்கினார். போக்குவரத்து நிறுத்தப்படவில்லை."
        for text, ids in (("The finance minister gave 40 crore for the bridge on June 5.", ["A-1"]), ("Traffic was not stopped.", ["A-2"]),
                          ("நிதி அமைச்சர் பாலத்துக்கு 40 கோடி ஒதுக்கினார்.", ["A-1"])):
            self.assertEqual(self.summary(text, *ids, left=tamil), text)
        self.assertIn("a prime minister", self.summary("The prime minister gave 40 crore.", "A-1", left=tamil))

    def test_an_unproven_translation_is_labelled(self):
        note = "their full meaning is unverified"
        for text, expected in (("ISRO uses the slingshot method.", True), ("இஸ்ரோ ஸ்லிங் ஷாட் கோட்பாட்டை பயன்படுத்துகிறது.", False)):
            reply = {"points": [{"kind": "ONLY_A", "summary": text, "a": ["A-4"], "b": []}]}
            result = compare_articles(ComparisonWordingTests.bbc, ComparisonWordingTests.hindu, lambda prompt: reply)
            self.assertEqual((result.points[0].summary, any(note in item for item in result.limitations)), (text, expected))


if __name__ == "__main__":
    unittest.main()
