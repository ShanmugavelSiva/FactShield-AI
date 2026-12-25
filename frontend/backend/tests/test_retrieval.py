"""Phase 2 M3 tests: storage, BM25, vectors and rank fusion. Embeddings are always faked."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.rag.embeddings import OllamaEmbedder, ProviderUnavailable
from app.rag.models import Article, ComponentStatus, ExtractionStatus
from app.rag.retriever import HybridRetriever, reciprocal_rank_fusion
from app.rag.store import EvidenceStore, keyword_coverage, query_terms
from app.rag.vector_store import ChromaIndex

TEXTS = {
    "t20": "India won the T20 World Cup in Ahmedabad on 8 March 2026.",
    "hockey": "India last won the Hockey World Cup in 1975, the federation said.",
    "5g": "UNICEF said that 5G technology does not cause COVID-19.",
    "4g": "The operator will switch off its 4G network in Kerala next year.",
    "moon": "சந்திரயான்-3 விண்கலம் நிலவின் தென்துருவத்தில் வெற்றிகரமாக தரையிறங்கியது.",
    "bank": "ரெப்போ வட்டி விகிதத்தை ரிசர்வ் வங்கி 6% ஆக உயர்த்தியது.",
    "phone": "The SM-G991B and iPhone 15 were recalled, along with 10,000 chargers.",
}


def article(key, text, publisher="Example News", content_hash=None):
    return Article(
        article_id=key, original_url=f"https://news.example/{key}", canonical_url=f"https://news.example/{key}",
        fetched_at="2026-12-25T00:00:00+00:00", extraction_status=ExtractionStatus.FULL_ARTICLE, article_text=text,
        content_hash=content_hash or f"{key:0<8}hash", publisher=publisher, title=f"Title {key}", publication_date="2026-03-08",
    )


class FakeEmbedder:
    """Maps texts to a few topics, so that different wording can share a meaning."""

    model = "fake"
    topics = (("moon", "lunar", "நிலவ"), ("cricket", "T20"), ("5G", "phone mast"), ("interest", "வட்டி"))

    def __init__(self):
        self.down, self.documents = False, []

    def _vector(self, text):
        if self.down:
            raise ProviderUnavailable("down")
        return [1.0 if any(word in text for word in topic) else 0.01 * (index + 1) for index, topic in enumerate(self.topics)]

    def embed_documents(self, texts):
        self.documents += texts
        return [self._vector(text) for text in texts]

    def embed_query(self, text):
        return self._vector(text)


class MemoryIndex:
    """Same behaviour as ChromaIndex, without the package."""

    def __init__(self):
        self.items = {}

    def ids(self):
        return set(self.items)

    def count(self):
        return len(self.items)

    def add(self, chunks, vectors):
        self.items |= {chunk.chunk_id: (chunk, vector) for chunk, vector in zip(chunks, vectors)}

    def delete(self, chunk_ids):
        for chunk_id in chunk_ids:
            self.items.pop(chunk_id, None)

    def search(self, vector, limit, article_ids=None, publisher=None):
        def cosine(other):
            size = (sum(x * x for x in vector) * sum(x * x for x in other)) ** 0.5
            return sum(x * y for x, y in zip(vector, other)) / size

        rows = [
            (key, cosine(value)) for key, (chunk, value) in self.items.items()
            if (article_ids is None or chunk.article_id in article_ids) and publisher in {None, chunk.publisher}
        ]
        return sorted(rows, key=lambda row: (-row[1], row[0]))[:limit]


def build(texts=TEXTS, **options):
    embedder, index = FakeEmbedder(), MemoryIndex()
    retriever = HybridRetriever(EvidenceStore(), embedder, lambda: index, **options)
    for key, text in texts.items():
        item = article(key, text)
        retriever._store.save(item)
        retriever.index(item)
    return retriever, embedder, index


def ids(response):
    return [result.chunk.article_id for result in response.results]


class KeywordTests(unittest.TestCase):
    def setUp(self):
        self.store = build()[0]._store

    def best(self, query, **filters):
        found = self.store.keyword_search(query, 5, **filters)
        return found[0][0].split("_")[0] if found else None

    def test_numbers_and_identifiers_are_exact(self):
        for query, expected in (("T20", "t20"), ("5G", "5g"), ("4G", "4g"), ("COVID-19", "5g"), ("SM-G991B", "phone"),
                                ("iPhone 15", "phone"), ("10,000", "phone"), ("8 March 2026", "t20"), ("1975", "hockey"), ("6%", "bank")):
            with self.subTest(query):
                self.assertEqual(self.best(query), expected)
        self.assertEqual(self.store.keyword_search("3G", 5), [])

    def test_tamil_words_match_despite_different_endings(self):
        for query, expected in (("சந்திரயான்", "moon"), ("நிலவில்", "moon"), ("வங்கியின் வட்டி", "bank"), ("சந்திரயானை", "moon")):
            with self.subTest(query):
                self.assertEqual(self.best(query), expected)

    def test_mixed_language_query_uses_both(self):
        found = [key.split("_")[0] for key, _ in self.store.keyword_search("T20 மற்றும் ரிசர்வ் வங்கி", 5)]
        self.assertEqual(set(found[:2]), {"t20", "bank"})

    def test_query_terms(self):
        self.assertEqual(query_terms('Is "5G" the cause of COVID-19?')[0], ["5G", "cause", "COVID-19"])
        self.assertEqual(query_terms("to be or not")[0], ["not"])
        self.assertEqual(query_terms("The")[0], ["The"])
        self.assertEqual(query_terms("?!"), ([], []))

    def test_search_operators_are_plain_text(self):
        for query in ('"', "T20 OR", "NEAR(", "body:T20", "T20*", "^India", "a AND NOT b", "'; DROP TABLE chunks; --", "-", ""):
            with self.subTest(query):
                self.store.keyword_search(query, 5)
        self.assertEqual(self.best("T20"), "t20")

    def test_filters(self):
        self.assertEqual(self.best("World Cup", article_ids=["hockey"]), "hockey")
        self.assertIsNone(self.best("World Cup", article_ids=[]))
        self.assertIsNone(self.best("World Cup", publisher="Other"))


class FusionTests(unittest.TestCase):
    def test_rrf_arithmetic(self):
        fused = reciprocal_rank_fusion([([("a", 9), ("b", 5)], 1), ([("b", 0.9), ("c", 0.1)], 1)])
        self.assertEqual([key for key, _ in fused], ["b", "a", "c"])
        self.assertAlmostEqual(dict(fused)["b"], 1 / 62 + 1 / 61)
        weighted = reciprocal_rank_fusion([([("a", 1)], 1), ([("b", 1)], 2)], k=10)
        self.assertEqual(weighted, [("b", 2 / 11), ("a", 1 / 11)])

    def test_ties_have_a_fixed_order(self):
        rankings = [([("z", 1)], 1), ([("a", 1)], 1)]
        self.assertEqual([key for key, _ in reciprocal_rank_fusion(rankings)], ["a", "z"])
        self.assertEqual(reciprocal_rank_fusion([]), [])


class HybridTests(unittest.TestCase):
    def test_meaning_finds_what_keywords_miss(self):
        retriever, _, _ = build()
        result = retriever.search("lunar touchdown").results[0]
        self.assertEqual((result.chunk.article_id, result.keyword_rank, result.semantic_rank), ("moon", None, 1))

    def test_results_keep_source_and_scores_and_are_repeatable(self):
        retriever, _, _ = build()
        response = retriever.search("T20 cricket World Cup", limit=3)
        self.assertEqual(response, retriever.search("T20 cricket World Cup", limit=3))
        self.assertEqual(len(response.results), 3)
        top = response.results[0]
        self.assertEqual((top.chunk.article_id, top.keyword_rank, top.semantic_rank), ("t20", 1, 1))
        self.assertEqual((top.chunk.publisher, top.chunk.canonical_url, top.chunk.publication_date),
                         ("Example News", "https://news.example/t20", "2026-03-08"))
        self.assertGreater(top.keyword_score, 0)
        self.assertAlmostEqual(top.rrf_score, 2 / 61)

    def test_stray_keyword_matches_do_not_outvote_meaning(self):
        # In the M3 evaluation, "won" and "the" style matches pushed down the right Tamil passage.
        texts = {"moon": TEXTS["moon"], "a": "The company landed a contract.", "b": "The parcel landed late."}
        retriever, embedder, _ = build(texts)
        query = "Chandrayaan landed safely near the lunar south pole"
        found = retriever.search(query)
        self.assertEqual((found.results[0].chunk.article_id, found.results[0].keyword_rank), ("moon", None))
        self.assertEqual([result.keyword_rank for result in found.results], [None] * 3)
        # Without the semantic half, a weak keyword match is better than nothing.
        embedder.down = True
        self.assertEqual(set(ids(retriever.search(query))), {"a", "b"})

    def test_keyword_coverage(self):
        for query, key, expected in (("T20 World Cup", "t20", 1), ("T2 World Cup", "t20", 2 / 3), ("COVID-19 5G", "5g", 1),
                                     ("சந்திரயானை நிலவில்", "moon", 1), ("வங்கி T20", "bank", 0.5), ("?", "bank", 0)):
            with self.subTest(query):
                self.assertAlmostEqual(keyword_coverage(query, TEXTS[key]), expected)

    def test_filters_apply_to_both_methods(self):
        retriever, _, _ = build()
        self.assertEqual(set(ids(retriever.search("T20 World Cup", article_ids=["hockey", "5g"]))), {"hockey", "5g"})
        self.assertEqual(ids(retriever.search("T20 World Cup", article_ids=[])), [])
        self.assertEqual(ids(retriever.search("T20 World Cup", publisher="Other")), [])

    def test_copied_passages_count_once(self):
        texts = {"a": TEXTS["t20"], "b": TEXTS["t20"], "c": TEXTS["hockey"]}
        results = build(texts)[0].search("T20 World Cup").results
        self.assertEqual([result.chunk.article_id for result in results], ["a", "c"])
        self.assertEqual(results[0].also_in, ["b"])

    def test_outage_falls_back_to_keywords_and_is_reported(self):
        retriever, embedder, _ = build()
        embedder.down = True
        response = retriever.search("T20 World Cup")
        self.assertEqual((response.keyword_search, response.semantic_search), (ComponentStatus.OK, ComponentStatus.UNAVAILABLE))
        self.assertEqual(response.results[0].chunk.article_id, "t20")

    def test_passages_missed_in_an_outage_are_indexed_later(self):
        retriever, embedder, index = build({})
        embedder.down = True
        for key in ("t20", "moon"):
            retriever._store.save(article(key, TEXTS[key]))
            self.assertEqual(retriever.index(article(key, TEXTS[key])), 1)
        self.assertEqual(index.items, {})
        embedder.down = False
        self.assertEqual(retriever.search("T20").semantic_search, ComponentStatus.PARTIAL)
        self.assertEqual((retriever.sync_vectors(), len(index.items), retriever.sync_vectors()), (2, 2, 0))
        self.assertEqual(retriever.search("T20").semantic_search, ComponentStatus.OK)

    def test_changed_article_replaces_its_old_passages(self):
        retriever, _, index = build({"t20": TEXTS["t20"]})
        new = article("t20", "The final was moved to Chennai.", content_hash="changed1")
        retriever._store.save(new)
        retriever.index(new)
        self.assertEqual(retriever._store.keyword_search("Ahmedabad", 5), [])
        self.assertEqual(index.ids(), set(retriever._store.chunk_ids()))
        self.assertEqual(len(index.items), 1)

    def test_indexing_twice_does_not_embed_twice(self):
        retriever, embedder, _ = build({"t20": TEXTS["t20"]})
        retriever.index(article("t20", TEXTS["t20"]))
        self.assertEqual(embedder.documents, ["Title t20\n" + TEXTS["t20"]])

    def test_search_works_without_any_vector_setup(self):
        store = EvidenceStore()
        retriever = HybridRetriever(store)
        store.save(article("t20", TEXTS["t20"]))
        retriever.index(article("t20", TEXTS["t20"]))
        self.assertEqual(retriever.search("T20").semantic_search, ComponentStatus.UNAVAILABLE)


class PersistenceTests(unittest.TestCase):
    def test_articles_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "new" / "evidence.db"
            store = EvidenceStore(path)
            store.save(article("moon", TEXTS["moon"]))
            HybridRetriever(store).index(article("moon", TEXTS["moon"]))
            store.close()
            store = EvidenceStore(path)
            self.assertEqual(store.get("moon"), article("moon", TEXTS["moon"]))
            self.assertEqual(len(store.keyword_search("நிலவில்", 5)), 1)
            store.close()


class EmbedderTests(unittest.TestCase):
    def test_batches_and_query_instruction(self):
        def answer(url, json, timeout):
            return MagicMock(json=lambda: {"embeddings": [[float(len(text))] for text in json["input"]]})

        with patch("app.rag.embeddings.requests.post", side_effect=answer) as post:
            embedder = OllamaEmbedder()
            self.assertEqual(embedder.embed_documents(["x" * n for n in range(1, 21)]), [[float(n)] for n in range(1, 21)])
            embedder.embed_query("claim")
        self.assertEqual([len(call.kwargs["json"]["input"]) for call in post.call_args_list], [16, 4, 1])
        self.assertTrue(post.call_args.kwargs["json"]["input"][0].endswith("Query: claim"))

    def test_failures_become_one_error(self):
        bad = MagicMock(raise_for_status=MagicMock(side_effect=requests.HTTPError("404")))
        for result in (requests.ConnectionError(), requests.Timeout(), bad, MagicMock(json=lambda: {}),
                       MagicMock(json=lambda: {"embeddings": [[1.0]]}), MagicMock(json=lambda: {"embeddings": [[1.0], []]})):
            effect = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
            with self.subTest(result), patch("app.rag.embeddings.requests.post", **effect):
                with self.assertRaises(ProviderUnavailable):
                    OllamaEmbedder().embed_documents(["a", "b"])


class ChromaTests(unittest.TestCase):
    @unittest.skipIf(importlib.util.find_spec("chromadb"), "ChromaDB is installed")
    def test_missing_package_is_reported_as_unavailable(self):
        with self.assertRaises(ProviderUnavailable):
            ChromaIndex("unused", "fake")

    @unittest.skipUnless(importlib.util.find_spec("chromadb"), "needs requirements-rag.txt")
    def test_real_index(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            embedder = FakeEmbedder()
            store = EvidenceStore()
            retriever = HybridRetriever(store, embedder, lambda: ChromaIndex(folder, embedder.model))
            for key, text in TEXTS.items():
                store.save(article(key, text))
                retriever.index(article(key, text))
            response = retriever.search("lunar touchdown")
            self.assertEqual((response.semantic_search, response.results[0].chunk.article_id), (ComponentStatus.OK, "moon"))
            self.assertAlmostEqual(response.results[0].semantic_score, 1.0, places=2)
            self.assertEqual(set(ids(retriever.search("lunar", article_ids=["bank", "4g"], publisher="Example News"))), {"bank", "4g"})
            again = ChromaIndex(folder, embedder.model)
            self.assertEqual(again.ids(), set(store.chunk_ids()))
            self.assertEqual(ChromaIndex(folder, "another model").ids(), set())
            store.save(article("moon", "The mission ended.", content_hash="changed2"))
            self.assertEqual(again.ids(), set(store.chunk_ids()))
            with self.assertRaises(ProviderUnavailable):
                again.search([0.1, 0.2], 5)


if __name__ == "__main__":
    unittest.main()
