"""Model-version selection and prediction compatibility checks."""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import main as backend
from app.legacy_preprocessing import clean_text as clean_legacy_text
from app.preprocessing import clean_text as clean_candidate_text


RESPONSE_FIELDS = {
    "prediction", "confidence", "fake_probability", "real_probability",
    "explanation", "keywords",
}


def first_article(filename: str) -> str:
    with (BACKEND_DIR / filename).open("r", encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle))
    return f"{row.get('title') or ''} {row.get('text') or ''}"


class LegacyCleanerGoldenTests(unittest.TestCase):
    def test_legacy_cleaner_matches_commit_14a20d5(self):
        cases = [
            ("BREAKING: Policy 2024 isn't FINAL!", "breaking policy isn t final"),
            ("Read https://example.com/story and www.example.org today.", "read and today"),
            ("Café — 5G cost $12.50", "caf g cost"),
            ("  MULTIPLE\n spaces\t here  ", "multiple spaces here"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_legacy_text(raw), expected)


class ModelVersionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundles = {
            version: backend.load_model_bundle(version)
            for version in ("production", "candidate")
        }
        cls.fixtures = {
            0: first_article("Fake.csv"),
            1: first_article("True.csv"),
        }

    def test_production_is_the_default_and_candidate_requires_explicit_selection(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(backend.resolve_model_version(), "production")
        with patch.dict(os.environ, {"FACTSHIELD_MODEL_VERSION": "candidate"}, clear=True):
            self.assertEqual(backend.resolve_model_version(), "candidate")
        self.assertEqual(backend.resolve_model_version("production"), "production")
        with self.assertRaisesRegex(ValueError, "FACTSHIELD_MODEL_VERSION"):
            backend.resolve_model_version("unknown")
        self.assertEqual(backend.MODEL_BUNDLE.version, backend.MODEL_VERSION)

    def test_each_model_bundle_has_its_matching_artifacts_and_cleaner(self):
        production = self.bundles["production"]
        candidate = self.bundles["candidate"]
        self.assertEqual(production.model_path, backend.MODEL_PATH)
        self.assertEqual(production.vectorizer_path, backend.VECTORIZER_PATH)
        self.assertEqual(candidate.model_path, backend.CANDIDATE_MODEL_PATH)
        self.assertEqual(candidate.vectorizer_path, backend.CANDIDATE_VECTORIZER_PATH)
        self.assertIs(production.cleaner, clean_legacy_text)
        self.assertIs(candidate.cleaner, clean_candidate_text)
        self.assertEqual(production.model.classes_.tolist(), [0, 1])
        self.assertEqual(candidate.model.classes_.tolist(), [0, 1])

    def test_missing_candidate_artifact_fails_without_fallback(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            missing = Path(temp_dir) / "not-present.pkl"
            candidate_config = dict(backend.MODEL_CONFIGS["candidate"])
            candidate_config["model_path"] = missing
            candidate_config["vectorizer_path"] = missing
            with patch.dict(backend.MODEL_CONFIGS, {"candidate": candidate_config}):
                with self.assertRaisesRegex(FileNotFoundError, "No other model version was loaded"):
                    backend.load_model_bundle("candidate")

    def test_fake_and_real_responses_for_both_model_configurations(self):
        for version, bundle in self.bundles.items():
            for expected_label, raw_text in self.fixtures.items():
                with self.subTest(version=version, expected_label=expected_label):
                    result = backend.run_prediction(raw_text, model_bundle=bundle)
                    expected_name = "FAKE" if expected_label == 0 else "REAL"
                    self.assertEqual(result["prediction"], expected_name)
                    self.assertEqual(set(result), RESPONSE_FIELDS)
                    self.assertAlmostEqual(result["fake_probability"] + result["real_probability"], 1.0, places=8)

                    cleaned = bundle.cleaner(raw_text)
                    features = bundle.vectorizer.transform([cleaned])
                    probabilities = bundle.model.predict_proba(features)[0]
                    class_indices = {int(label): i for i, label in enumerate(bundle.model.classes_)}
                    self.assertAlmostEqual(result["fake_probability"], float(probabilities[class_indices[0]]), places=8)
                    self.assertAlmostEqual(result["real_probability"], float(probabilities[class_indices[1]]), places=8)
                    expected_confidence = result["fake_probability"] if expected_label == 0 else result["real_probability"]
                    self.assertAlmostEqual(result["confidence"], expected_confidence, places=8)
                    self.assertIsInstance(result["keywords"], list)
                    self.assertTrue(result["keywords"])
                    self.assertTrue({"word", "influence"}.issubset(result["keywords"][0]))

    def test_short_claim_unknown_guard_is_identical_for_both_models(self):
        short_claim = "Officials say the new policy is not approved."
        for version, bundle in self.bundles.items():
            with self.subTest(version=version):
                result = backend.run_prediction(short_claim, model_bundle=bundle)
                self.assertEqual(set(result), RESPONSE_FIELDS)
                self.assertEqual(result["prediction"], "UNKNOWN")
                self.assertEqual(result["confidence"], 0.0)
                self.assertEqual(result["fake_probability"], 0.0)
                self.assertEqual(result["real_probability"], 0.0)
                self.assertEqual(result["keywords"], [])

    def test_shared_short_claim_threshold_boundary_for_both_models(self):
        twenty_nine_words = " ".join(["officials"] * 29)
        thirty_shared_words = " ".join(["can't"] * 15)  # expands to 30 guard words
        for version, bundle in self.bundles.items():
            with self.subTest(version=version):
                self.assertEqual(backend.run_prediction(twenty_nine_words, model_bundle=bundle)["prediction"], "UNKNOWN")
                self.assertNotEqual(backend.run_prediction(thirty_shared_words, model_bundle=bundle)["prediction"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
