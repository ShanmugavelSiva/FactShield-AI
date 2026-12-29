"""One known way for a comparison summary to say more than its sentences, each with a wording that is fine."""

from __future__ import annotations

import unittest

from app.rag.wording import missing_name, overstated

# (kind, summary that says too much, cited sentence, sentence that would show it)
OVERSTATED = (
    ("cause", "Heavy rain caused the bridge collapse.", "The bridge collapsed after heavy rain.", "The bridge collapse was caused by heavy rain."),
    ("effect", "The new rule reduced accidents.", "The new rule began in May, and accidents were counted.", "The new rule reduced accidents by half."),
    ("effect", "The plan led to protests in the town.", "The plan was public and protests took place in the town.", "The plan led to protests in the town."),
    ("role", "The minister opened the bridge.", "The mayor opened the bridge.", "The minister opened the bridge."),
    ("ownership", "The bridge is owned by the town.", "The bridge is used by the town.", "The town is the owner of the bridge."),
    ("only", "The bridge is exclusively for buses.", "Buses use the bridge.", "The bridge is only for buses."),
    ("first", "It was the first bridge in the region.", "It was a bridge in the region.", "It was the first bridge in the region."),
    ("all", "All workers at the bridge were rescued.", "Some workers at the bridge were rescued.", "All workers at the bridge were rescued."),
    ("never", "The old bridge never reopened.", "The old bridge was closed.", "The old bridge was never opened again."),
    ("date", "The bridge opened on 5 August.", "The bridge opened on 7 August.", "On August 5 the bridge opened."),
    ("duration", "The work on the bridge took 40 days.", "The work on the bridge took 14 days.", "The work on the bridge took forty days."),
    ("number", "The bridge cost 40 crore rupees.", "The bridge cost 14 crore rupees.", "The bridge cost 40 crore rupees."),
    ("denial", "The bridge did not open on Monday.", "The bridge opened on Monday.", "The bridge did not open on Monday."),
    ("denial left out", "The bridge opened on Monday.", "The bridge did not open on Monday.", "The bridge opened on Monday."),
    ("plan", "The bridge opened in May.", "The bridge is expected to open in May.", "The bridge opened in May."),
    ("estimate", "The bridge opened in May.", "The bridge may open in May.", "The bridge opened in May."),
)


class SummaryTests(unittest.TestCase):
    def test_each_kind_of_overstatement(self):
        for kind, summary, cited, enough in OVERSTATED:
            with self.subTest(kind, summary=summary):
                self.assertIsNotNone(overstated(summary, [cited]))
                self.assertIsNone(overstated(summary, [enough]))

    def test_a_summary_may_speak_of_a_plan(self):
        cited = ["The bridge is expected to open in May."]
        for summary in ("The bridge is expected to open in May.", "The article describes the plan to open the bridge in May.", "The bridge may open in May."):
            self.assertIsNone(overstated(summary, cited), summary)

    def test_names_and_places(self):
        cited = "The mayor Arun Kumar opened the bridge in Salem."
        article = cited + " Later Priya Raman spoke in Madurai."
        for summary in ("The bridge in Madurai was opened.", "The bridge was opened by Raman.", "The bridge was opened by Lakshmi."):
            self.assertIsNotNone(missing_name(summary, cited, article), summary)
        self.assertIsNone(missing_name("The bridge in Salem was opened by Arun Kumar.", cited, article))


if __name__ == "__main__":
    unittest.main()
