"""Tamil wording in the evidence rules. Written by a language model and not yet read by a fluent reviewer."""

from __future__ import annotations

import unittest

from app.evidence.assessment import is_forecast
from app.evidence.claims import normalize_for_match
from app.evidence.models import Stance, Verdict
from app.rag.figures import missing_figures
from app.rag.followup import _SUGGESTIONS
from app.rag.relevance import _denies, days, durations
from app.rag.wording import overstated
from tests.test_scenarios import assess


class WordTests(unittest.TestCase):
    def test_plans_and_estimates(self):
        for text in (
            "போட்டி நாளை நடைபெறவுள்ளது", "பாலம் அடுத்த மாதம் திறக்கப்பட உள்ளது", "அரசு பாலம் கட்ட திட்டமிட்டுள்ளது", "பாலம் திறக்கப்படும்",
            "பாலம் அடுத்த மாதம் திறக்கப்படும் என்று அமைச்சர் கூறினார்", "மழை பெய்யக்கூடும்", "பணிகள் நாளை தொடங்க உள்ளன",
            "அவர் நாளை பதவியேற்க இருக்கிறார்", "பயணம் 40 நாட்கள் ஆகும்", "பிரதமர் நாளை சென்னை வரவுள்ளார்",
        ):
            self.assertTrue(is_forecast(text), text)

    def test_reports_are_not_plans(self):
        for text in (
            "பாலம் திறக்கப்பட்டது", "பாலம் திறக்கப்பட்டுள்ளது", "விண்கலம் திட்டமிட்டபடி தரையிறங்கியது", "அவர் சென்னை வந்திருக்கிறார்",
            "பாம்பன் என அழைக்கப்படும் பாலம் திறக்கப்பட்டது", "பயணம் 40 நாட்கள் ஆனது", "மொத்த உள்ளாட்சி இடங்கள் நிரப்பப்பட்டன",
        ):
            self.assertFalse(is_forecast(text), text)

    def test_denials(self):
        for text in ("அவர் வரமாட்டார்", "இது உண்மை அல்ல", "பாலம் திறக்கப்படவில்லை", "அனுமதி கிடையாது", "இதை ஏற்க முடியாது", "அரசு மறுத்தது", "இந்தத் தகவல் உண்மைக்குப் புறம்பானது"):
            self.assertTrue(_denies(text), text)
        for text in ("இன்று அல்லது நாளை", "பாலம் திறக்கப்பட்டது", "அவர் முடிவு செய்தார்", "முடியாட்சி நாடு"):
            self.assertFalse(_denies(text), text)

    def test_numbers_and_dates_in_every_spelling(self):
        for text in ("40 நாட்கள்", "நாற்பது நாட்கள்", "௪௦ நாட்கள்", "40 நாட்களில்"):
            self.assertEqual(durations(text), {"day": {40.0}}, text)
        for text in ("ஆகஸ்ட் 5-ம் தேதி", "ஆக.5-ம் தேதி", "ஆக. 5", "ஆகஸ்டு 5", "5 ஆகஸ்ட் 2023", "ஆகஸ்ட் ௫"):
            self.assertEqual(days(text), {(8, 5)}, text)
        self.assertEqual(days("மேலும் 5 பேர்"), set())
        self.assertEqual(missing_figures("விபத்தில் 40 பேர் இறந்தனர்", "விபத்தில் நாற்பது பேர் இறந்தனர்"), [])
        # ஆறுதல் (comfort) begins with ஆறு (six), and பத்திரிகை (newspaper) nearly with பத்து (ten).
        self.assertNotEqual(missing_figures("விபத்தில் 6 பேர் இறந்தனர்", "உறவினர்களுக்கு ஆறுதல் கூறப்பட்டது"), [])
        self.assertEqual(normalize_for_match("௨௦௨௬"), "2026")


class VerdictTests(unittest.TestCase):
    def check(self, claim, sentence, verdict="SUPPORTED", stance="supports"):
        found = assess(claim, verdict, [(sentence, stance)], {"one": sentence}).claims[0]
        self.assertEqual(found.evidence[0].quote, sentence)  # exactly as on the page
        return found.verdict, found.evidence[0].stance

    def test_a_plan_does_not_show_that_it_happened(self):
        claim = "கரூர் ஆற்றுப் பாலம் திறக்கப்பட்டது"
        self.assertEqual(self.check(claim, "கரூர் ஆற்றுப் பாலம் அடுத்த மாதம் திறக்கப்படும்"), (Verdict.UNVERIFIED, Stance.CONTEXT))
        self.assertEqual(self.check(claim, "கரூர் ஆற்றுப் பாலம் திங்கட்கிழமை திறக்கப்பட்டது"), (Verdict.SUPPORTED, Stance.SUPPORTS))

    def test_other_dates_and_numbers(self):
        claim = "கரூர் ஆற்றுப் பாலம் ஆகஸ்ட் 5 அன்று திறக்கப்பட்டது"
        self.assertEqual(self.check(claim, "கரூர் ஆற்றுப் பாலம் ஆக.7-ம் தேதி திறக்கப்பட்டது")[0], Verdict.UNVERIFIED)
        self.assertEqual(self.check(claim, "கரூர் ஆற்றுப் பாலம் ஆக.5-ம் தேதி திறக்கப்பட்டது")[0], Verdict.SUPPORTED)
        claim = "கரூர் விபத்தில் 14 பேர் உயிரிழந்தனர்"
        self.assertEqual(self.check(claim, "கரூர் விபத்தில் நான்கு பேர் உயிரிழந்தனர்")[0], Verdict.UNVERIFIED)
        self.assertEqual(self.check(claim, "கரூர் விபத்தில் பதினான்கு பேர் உயிரிழந்தனர்")[0], Verdict.SUPPORTED)

    def test_a_denial_that_the_ai_left_out(self):
        claim, denial = "கரூர் ஆற்றுப் பாலம் திங்கட்கிழமை திறக்கப்பட்டது", "கரூர் ஆற்றுப் பாலம் திங்கட்கிழமை திறக்கப்பட்டது உண்மை அல்ல."
        found = assess(claim, "SUPPORTED", [(claim + ".", "supports")], {"one": claim + ".", "two": denial}).claims[0]
        self.assertEqual(found.verdict, Verdict.UNVERIFIED)
        self.assertIn(denial, [item.quote for item in found.evidence])


class OutputTests(unittest.TestCase):
    def test_every_question_exists_in_both_languages(self):
        for english, tamil in _SUGGESTIONS.values():
            self.assertTrue(any("\u0b80" <= char <= "\u0bff" for char in tamil))
            self.assertEqual(english.count("{}"), tamil.count("{}"))
            self.assertTrue(tamil.endswith(("?", ".")))

    def test_a_tamil_summary_must_not_add_a_number_or_drop_a_denial(self):
        cited = ["கரூர் பாலம் ஆகஸ்ட் 5 அன்று திறக்கப்பட்டது."]
        self.assertIsNone(overstated("கரூர் பாலம் ஆகஸ்ட் 5 அன்று திறக்கப்பட்டது", cited))
        self.assertIsNotNone(overstated("கரூர் பாலம் ஆகஸ்ட் 7 அன்று திறக்கப்பட்டது", cited))
        self.assertIsNotNone(overstated("கரூர் பாலம் ஆகஸ்ட் 5 அன்று திறக்கப்படவில்லை", cited))
        self.assertIsNotNone(overstated("கரூர் பாலம் திறக்கப்பட்டது", ["கரூர் பாலம் ஆகஸ்ட் 5 அன்று திறக்கப்படும்."]))
        self.assertIsNotNone(overstated("மழை காரணமாக கரூர் பாலம் இடிந்தது", ["கரூர் பாலம் நேற்று இடிந்தது."]))
        self.assertIsNotNone(overstated("கரூர் பாலம் மாவட்டத்தின் முதல் பாலம்", ["கரூர் பாலம் மாவட்டத்தில் உள்ளது."]))


if __name__ == "__main__":
    unittest.main()
