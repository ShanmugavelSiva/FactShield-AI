"""Phase 2 M2 tests: splitting articles into passages."""

from __future__ import annotations

import sys
import unicodedata
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.rag.chunker import chunk_article, sentence_spans
from app.rag.config import ChunkLimits
from app.rag.models import Article, ExtractionStatus

SMALL = ChunkLimits(target_chars=120, max_chars=200, min_chars=40, max_overlap_chars=80)


def article(text, status=ExtractionStatus.FULL_ARTICLE, **fields):
    values = {
        "article_id": "art_1", "original_url": "https://news.example/a", "fetched_at": "2026-12-25T00:00:00+00:00",
        "extraction_status": status, "article_text": text, "content_hash": "abcdef0123456789", "publisher": "Example News",
        "title": "A title", "canonical_url": "https://news.example/story", "publication_date": "2026-03-08",
    }
    return Article(**(values | fields))


def sentences(text):
    return [text[begin:end] for begin, end in sentence_spans(text)]


class SentenceTests(unittest.TestCase):
    def test_abbreviations_numbers_and_dates_stay_whole(self):
        for text in (
            "Dr. A. Kumar paid Rs. 1,200 on 3 Dec. 2026.", "Growth was 5.5% in No. 10 areas.", "India vs. New Zealand drew 86,000 fans.",
            "விலை ரூ. 12 ஆக உயர்ந்தது.", "அது டிச. 5 முதல் அமலாகும்.", "திரு. மு. க. ஸ்டாலின் பேசினார்.", "He works at Acme Inc. in Chennai.",
        ):
            with self.subTest(text):
                self.assertEqual(sentences(text), [text])

    def test_real_sentence_ends_are_kept(self):
        self.assertEqual(sentences("He denied it. The report was false! என்ன நடந்தது? அவர் மறுத்தார்."),
                         ["He denied it.", "The report was false!", "என்ன நடந்தது?", "அவர் மறுத்தார்."])
        self.assertEqual(len(sentences("The bridge opened in 2026. It cost Rs. 5 crore.")), 2)


class ChunkTests(unittest.TestCase):
    def check(self, item, limits):
        """Rules that hold for every article."""
        chunks = chunk_article(item, limits)
        text = item.article_text
        covered = [False] * len(text)
        for index, chunk in enumerate(chunks):
            self.assertEqual(chunk.chunk_text, text[chunk.start:chunk.end])
            self.assertEqual(chunk.chunk_index, index)
            self.assertLessEqual(len(chunk.chunk_text), limits.max_chars + limits.min_chars)
            self.assertTrue(chunk.chunk_text.strip())
            for sentence in chunk.sentences:
                self.assertIn(sentence, chunk.chunk_text)
            covered[chunk.start:chunk.end] = [True] * (chunk.end - chunk.start)
        self.assertEqual([char for char, done in zip(text, covered) if not done and not char.isspace()], [])
        self.assertEqual(len({chunk.chunk_id for chunk in chunks}), len(chunks))
        return chunks

    def test_nothing_is_lost_in_english_tamil_and_mixed_text(self):
        english = "\n".join(f"Paragraph {n} says the bridge reopened. It cost Rs. {n},200 on {n} Dec. 2026, officials said." for n in range(1, 12))
        tamil = "\n".join(f"{n}-வது பத்தி: பாலம் மீண்டும் திறக்கப்பட்டது. இதற்கு ரூ. {n},200 செலவானது என்று அதிகாரிகள் தெரிவித்தனர்." for n in range(1, 12))
        mixed = "\n".join(f"T20 World Cup {n}: இந்தியா வென்றது. 5G மற்றும் COVID-19 குறித்து ICC தெரிவித்தது." for n in range(1, 12))
        for text in (english, tamil, mixed, "One short line."):
            for limits in (SMALL, ChunkLimits()):
                with self.subTest(text[:30], max_chars=limits.max_chars):
                    self.check(article(text), limits)

    def test_source_details_are_on_every_chunk(self):
        chunks = self.check(article("\n".join(f"Bridge {n} reopened on Monday, officials said." for n in range(12))), SMALL)
        for chunk in chunks:
            self.assertEqual(
                (chunk.article_id, chunk.publisher, chunk.title, chunk.canonical_url, chunk.publication_date),
                ("art_1", "Example News", "A title", "https://news.example/story", "2026-03-08"),
            )

    def test_overlap_repeats_one_sentence_and_can_be_turned_off(self):
        text = " ".join(f"Sentence number {n} describes the event in the city." for n in range(12))
        chunks = self.check(article(text), SMALL)
        for left, right in zip(chunks, chunks[1:]):
            self.assertEqual(left.sentences[-1], right.sentences[0])
        plain = self.check(article(text), ChunkLimits(120, 200, 40, 0))
        self.assertEqual(sum(len(chunk.sentences) for chunk in plain), 12)

    def test_long_sentences_are_cut_between_ordinary_words(self):
        text = "The report said that " + "".join(
            f"the people of {town} were waiting near New Delhi with 86,000 T20 fans on 3 December 2026 and "
            for town in ("madurai", "karur", "salem", "erode", "theni", "vellore", "tenkasi", "ooty")
        ) + "left."
        chunks = self.check(article(text), SMALL)
        self.assertGreater(len(chunks), 3)
        for chunk in chunks:
            self.assertEqual(chunk.sentences, [])  # a fragment must never be quoted as a sentence
            self.assertNotIn(chunk.chunk_text.split()[-1], {"New", "86,000", "3", "December"})
        joined = " ".join(chunk.chunk_text for chunk in chunks)
        self.assertEqual(joined, text)

    def test_text_without_spaces_keeps_vowel_signs(self):
        chunks = self.check(article("".join("கொ" * (n % 7 + 1) + "மி" for n in range(80))), SMALL)
        for chunk in chunks:
            self.assertFalse(unicodedata.category(chunk.chunk_text[0]).startswith("M"))

    def test_supporting_and_contradicting_sentences_stay_quotable(self):
        text = "A viral post claims 5G causes COVID-19. UNICEF said that this is false.\n" + "Other details follow in this paragraph.\n" * 3
        chunks = chunk_article(article(text.strip()), SMALL)
        self.assertEqual(chunks[0].sentences[:2], ["A viral post claims 5G causes COVID-19.", "UNICEF said that this is false."])

    def test_repeated_and_empty_passages_are_dropped(self):
        block = "Follow our channel for the latest news and updates from every district of the state, including weather and traffic reports."
        limits = ChunkLimits(target_chars=50, max_chars=130, min_chars=20, overlap_sentences=0)
        self.assertEqual(len(chunk_article(article("\n".join([block] * 4)), limits)), 1)
        self.assertEqual(chunk_article(article("* * *\n---"), limits), [])

    def test_only_full_articles_are_chunked(self):
        for status in ExtractionStatus:
            if status is not ExtractionStatus.FULL_ARTICLE:
                self.assertEqual(chunk_article(article("Text that must not be used.", status)), [])
        self.assertEqual(chunk_article(article(None)), [])

    def test_ids_are_stable_and_change_with_the_text(self):
        first = chunk_article(article("The bridge reopened."))
        self.assertEqual(first, chunk_article(article("The bridge reopened.")))
        self.assertNotEqual(first[0].chunk_id, chunk_article(article("The bridge closed.", content_hash="ffff"))[0].chunk_id)


if __name__ == "__main__":
    unittest.main()
