"""Parity tests for candidate training and FastAPI inference preprocessing."""

from __future__ import annotations

import sys
import unittest
import re
import unicodedata
from pathlib import Path

import joblib

BACKEND_DIR = Path(__file__).resolve().parents[1]
MODEL_DIR = BACKEND_DIR / "app" / "ml_model"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.preprocessing import clean_text
from app.legacy_preprocessing import clean_text as legacy_clean_text
from app import main as backend
from benchmark_models import candidate_clean_text
from train_model import clean_text as training_clean_text


class PreprocessingParityTests(unittest.TestCase):
    def test_all_training_and_inference_entry_points_share_same_function(self):
        self.assertIs(training_clean_text, clean_text)
        self.assertIs(candidate_clean_text, clean_text)
        self.assertIs(backend.load_model_bundle("candidate").cleaner, clean_text)
        self.assertIs(backend.load_model_bundle("production").cleaner, legacy_clean_text)

    def test_unicode_normalization_and_punctuation(self):
        sample = "ＦＡＣＴＳＨＩＥＬＤ — Update: 2020, U.S. figures rose 12.5%!"
        expected = "factshield - update: 2020, u.s. figures rose 12.5%!"
        self.assertEqual(clean_text(sample), expected)
        self.assertEqual(backend.load_model_bundle("candidate").cleaner(sample), expected)

    def test_url_removal_is_consistent(self):
        sample = "Read https://example.com/story and www.example.org today."
        expected = "read and today."
        self.assertEqual(training_clean_text(sample), expected)
        self.assertEqual(backend.load_model_bundle("candidate").cleaner(sample), expected)

    def test_contractions_expand_without_losing_negation(self):
        sample = "I CAN’T believe it; the policy shouldn't change, and they won't act."
        expected = "i can not believe it; the policy should not change, and they will not act."
        self.assertEqual(clean_text(sample), expected)
        self.assertEqual(backend.load_model_bundle("candidate").cleaner(sample), expected)

    def test_cannot_digits_and_meaningful_punctuation_are_preserved(self):
        sample = "Cannot use 5G? It is 100% not approved."
        expected = "cannot use 5g? it is 100% not approved."
        self.assertEqual(clean_text(sample), expected)
        self.assertEqual(backend.load_model_bundle("candidate").cleaner(sample), expected)

    def test_whitespace_is_normalized(self):
        sample = "  The\n\tclaim   cannot stand.  "
        expected = "the claim cannot stand."
        self.assertEqual(clean_text(sample), expected)
        self.assertEqual(backend.load_model_bundle("candidate").cleaner(sample), expected)

    def test_packaged_word_vectorizer_representation_is_unchanged(self):
        """Preserved punctuation should tokenize identically for this word model."""
        vectorizer = joblib.load(MODEL_DIR / "candidate" / "tfidf_vectorizer.pkl")

        def previous_candidate_cleaner(value):
            text = unicodedata.normalize("NFKC", str(value or "")).lower()
            text = re.sub(r"(?:https?://|www\.)\S+", " ", text)
            text = text.replace("’", "'").replace("‘", "'")
            text = re.sub(r"\bcan't\b", "can not", text)
            text = re.sub(r"\bwon't\b", "will not", text)
            text = re.sub(r"\bshan't\b", "shall not", text)
            text = re.sub(r"n't\b", " not", text)
            text = re.sub(r"[^a-z0-9\s']", " ", text)
            return re.sub(r"\s+", " ", text).strip()

        samples = [
            "ＦａｃｔＳｈｉｅｌｄ — 2020: 5.7% growth, not 5%!",
            "A claim can't be true; officials won't confirm it.",
            "The report says it shouldn't happen (see https://example.com).",
            "U.S. officials reported a 12-month review—nothing changed.",
        ]
        old_matrix = vectorizer.transform([previous_candidate_cleaner(text) for text in samples])
        shared_matrix = vectorizer.transform([clean_text(text) for text in samples])
        self.assertEqual((old_matrix != shared_matrix).nnz, 0)


if __name__ == "__main__":
    unittest.main()
