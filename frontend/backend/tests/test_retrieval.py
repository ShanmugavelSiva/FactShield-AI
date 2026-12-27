"""Phase 2 M3 tests: storage, BM25, vectors and rank fusion. Embeddings are always faked."""

from __future__ import annotations

import importlib.util
import json
import os
import random
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.rag import lean_reranker as lean
from app.rag.embeddings import OllamaEmbedder, ProviderUnavailable
from app.rag.models import Article, Chunk, ComponentStatus, ExtractionStatus
from app.rag.reranker import OnnxReranker
from app.rag.retriever import HybridRetriever, reciprocal_rank_fusion
from app.rag.store import EvidenceStore, keyword_coverage, query_terms
from app.rag.vector_store import ChromaIndex, SqliteIndex, open_vector_index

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
        def answer(url, json, timeout, allow_redirects):
            return MagicMock(status_code=200, json=lambda: {"embeddings": [[float(len(text))] for text in json["input"]]})

        with patch("app.rag.embeddings.requests.post", side_effect=answer) as post:
            embedder = OllamaEmbedder()
            self.assertEqual(embedder.embed_documents(["x" * n for n in range(1, 21)]), [[float(n)] for n in range(1, 21)])
            embedder.embed_query("claim")
        self.assertEqual([len(call.kwargs["json"]["input"]) for call in post.call_args_list], [16, 4, 1])
        self.assertTrue(post.call_args.kwargs["json"]["input"][0].endswith("Query: claim"))

    def test_failures_become_one_error(self):
        bad = MagicMock(raise_for_status=MagicMock(side_effect=requests.HTTPError("404")))
        for result in (requests.ConnectionError(), requests.Timeout(), bad, MagicMock(status_code=200, json=lambda: {}),
                       MagicMock(status_code=200, json=lambda: {"embeddings": [[1.0]]}), MagicMock(status_code=200, json=lambda: {"embeddings": [[1.0], []]})):
            effect = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
            with self.subTest(result), patch("app.rag.embeddings.requests.post", **effect):
                with self.assertRaises(ProviderUnavailable):
                    OllamaEmbedder().embed_documents(["a", "b"])


    def test_answers_that_cannot_be_compared_are_refused(self):
        for answer in ({"embeddings": [[1.0, 2.0], [1.0]]}, {"embeddings": [[1.0], [2.0]], "model": "another"}):
            with self.subTest(answer), patch("app.rag.embeddings.requests.post", return_value=MagicMock(status_code=200, json=lambda: answer)):
                with self.assertRaises(ProviderUnavailable):
                    OllamaEmbedder().embed_documents(["a", "b"])

    def test_the_token_of_a_remote_server_is_sent_only_over_https(self):
        answer = MagicMock(status_code=200, json=lambda: {"embeddings": [[1.0]]})
        for url, sent in (("https://embed.example", True), ("http://127.0.0.1:11434", True), ("http://embed.example", False)):
            settings = {"FACTSHIELD_OLLAMA_URL": url, "FACTSHIELD_OLLAMA_TOKEN": "secret-token"}
            with self.subTest(url), patch.dict("os.environ", settings), patch("app.rag.embeddings.requests.post", return_value=answer) as post:
                embedder = OllamaEmbedder.from_environment()
                if sent:
                    embedder.embed_query("a")
                    self.assertEqual(post.call_args.kwargs["headers"], {"Authorization": "Bearer secret-token"})
                else:
                    with self.assertRaises(ProviderUnavailable) as caught:
                        embedder.embed_query("a")
                    post.assert_not_called()
                    self.assertNotIn("secret-token", str(caught.exception))
        with patch("app.rag.embeddings.requests.post", return_value=answer) as post:
            OllamaEmbedder().embed_query("a")
            self.assertNotIn("headers", post.call_args.kwargs)


class RemoteEmbedderTests(unittest.TestCase):
    """A server on another computer. Nothing here is a real one."""

    def embed(self, *replies, texts=("a", "b"), **options):
        embedder = OllamaEmbedder("https://embed.example", retry_delay=0, **options)
        with patch("app.rag.embeddings.requests.post", side_effect=replies) as post:
            try:
                return embedder.embed_documents(list(texts)), post
            except ProviderUnavailable as error:
                return error, post

    def reply(self, body, status=200):
        response = requests.Response()
        response.status_code, response._content = status, json.dumps(body).encode()
        return response

    def test_the_other_interface(self):
        body = {"model": "qwen3-embedding:0.6b", "data": [{"index": 1, "embedding": [0, 1]}, {"index": 0, "embedding": [1, 0]}]}
        vectors, post = self.embed(self.reply(body), api="openai")
        self.assertEqual((vectors, post.call_args.args[0]), ([[1, 0], [0, 1]], "https://embed.example/v1/embeddings"))
        for data in ([], [{"index": 0, "embedding": [1]}], [{"index": 0, "embedding": [1]}] * 2, [{"embedding": [1]}] * 2, "x", None):
            self.assertIsInstance(self.embed(self.reply({"data": data}), api="openai")[0], ProviderUnavailable, data)
        with self.assertRaises(ValueError):
            OllamaEmbedder(api="other")

    def test_a_short_outage_is_tried_once_more_and_nothing_else_is(self):
        good = self.reply({"embeddings": [[1.0], [2.0]]})
        for first in (self.reply({}, 503), requests.ConnectionError()):
            vectors, post = self.embed(first, good)
            self.assertEqual((vectors, post.call_count), ([[1.0], [2.0]], 2))
        for replies, calls in (([self.reply({}, 503)] * 3, 2), ([requests.Timeout()] * 2, 1), ([self.reply({}, 401)] * 2, 1), ([self.reply({}, 429)] * 2, 1)):
            result, post = self.embed(*replies)
            self.assertIsInstance(result, ProviderUnavailable)
            self.assertEqual(post.call_count, calls)

    def test_a_redirect_is_not_followed(self):
        result, post = self.embed(self.reply({"embeddings": [[1.0], [2.0]]}, 307))
        self.assertIsInstance(result, ProviderUnavailable)
        self.assertIs(post.call_args.kwargs["allow_redirects"], False)

    def test_sizes_and_numbers_are_checked(self):
        for bad in ([[1.0], [float("nan")]], [[1.0], [float("inf")]], [["a"], ["b"]], [[0.0], [1.0]], [[True], [True]], {"a": 1}, [1, 2]):
            self.assertIsInstance(self.embed(self.reply({"embeddings": bad}))[0], ProviderUnavailable, bad)
        self.assertIsInstance(self.embed(self.reply({"embeddings": [[1.0], [2.0]]}), dimensions=1024)[0], ProviderUnavailable)
        embedder = OllamaEmbedder("https://embed.example")
        with patch("app.rag.embeddings.requests.post", side_effect=[self.reply({"embeddings": [[1.0]]}), self.reply({"embeddings": [[1.0, 2.0]]})]):
            embedder.embed_query("a")
            with self.assertRaises(ProviderUnavailable):
                embedder.embed_query("b")  # the server changed its model

    def test_the_search_says_that_only_keywords_were_used(self):
        store = EvidenceStore()
        store.save(article("moon", TEXTS["moon"]))
        retriever = HybridRetriever(store, OllamaEmbedder("https://embed.example", retry_delay=0), lambda: SqliteIndex(":memory:"))
        with patch("app.rag.embeddings.requests.post", side_effect=requests.ConnectionError()):
            retriever.index(article("moon", TEXTS["moon"]))
            found = retriever.search("நிலவில்", 5)
        self.assertEqual((found.semantic_search is ComponentStatus.OK, len(found.results)), (False, 1))


class VectorIndexTests(unittest.TestCase):
    @unittest.skipIf(importlib.util.find_spec("chromadb"), "ChromaDB is installed")
    def test_missing_package_is_reported_as_unavailable(self):
        with self.assertRaises(ProviderUnavailable):
            ChromaIndex("unused", "fake")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            self.assertIsInstance(open_vector_index(folder, "fake"), SqliteIndex)

    @unittest.skipUnless(importlib.util.find_spec("chromadb"), "needs requirements-rag.txt")
    def test_chroma(self):
        self.check_index(lambda folder, model: ChromaIndex(folder, model))

    def test_sqlite(self):
        self.check_index(lambda folder, model: SqliteIndex(Path(folder) / f"{model}.db"))

    def test_sqlite_search_in_blocks_equals_a_full_comparison(self):
        randomness = random.Random(1)
        chunks = [Chunk(chunk_id=f"c{n:04}", article_id=f"a{n % 7}", publisher=f"p{n % 3}", chunk_index=0, chunk_text="x", start=0, end=1)
                  for n in range(500)]
        vectors = [[randomness.gauss(0, 1) for _ in range(8)] for _ in chunks]
        index, memory = SqliteIndex(":memory:"), MemoryIndex()
        index.BLOCK = 64
        for each in (index, memory):
            each.add(chunks, vectors)
        for filters in ({}, {"article_ids": ["a1", "a5"]}, {"publisher": "p2"}, {"article_ids": ["a1"], "publisher": "p0"}):
            found, expected = (each.search(vectors[3], 10, **filters) for each in (index, memory))
            self.assertEqual([key for key, _ in found], [key for key, _ in expected])
            for (_, score), (_, right) in zip(found, expected):
                self.assertAlmostEqual(score, right, places=5)
        for bad in ([0.0] * 8, [float("nan")] * 8):
            with self.assertRaises(ProviderUnavailable):
                index.search(bad, 5)

    def check_index(self, make):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            embedder = FakeEmbedder()
            store = EvidenceStore()
            retriever = HybridRetriever(store, embedder, lambda: make(folder, embedder.model))
            for key, text in TEXTS.items():
                store.save(article(key, text))
                retriever.index(article(key, text))
            response = retriever.search("lunar touchdown")
            self.assertEqual((response.semantic_search, response.results[0].chunk.article_id), (ComponentStatus.OK, "moon"))
            self.assertAlmostEqual(response.results[0].semantic_score, 1.0, places=2)
            self.assertEqual(set(ids(retriever.search("lunar", article_ids=["bank", "4g"], publisher="Example News"))), {"bank", "4g"})
            again = make(folder, embedder.model)
            self.assertEqual(again.ids(), set(store.chunk_ids()))
            self.assertEqual(make(folder, "another model").ids(), set())
            store.save(article("moon", "The mission ended.", content_hash="changed2"))
            self.assertEqual(again.ids(), set(store.chunk_ids()))
            with self.assertRaises(ProviderUnavailable):
                again.search([0.1, 0.2], 5)


class FakeReranker:
    """Prefers passages about one word."""

    def __init__(self, word=None):
        self.word, self.seen = word, []

    def score(self, query, passages):
        self.seen.append((query, passages))
        if self.word is None:
            raise ProviderUnavailable("model file missing")
        return [float(self.word in text) for text in passages]


class RerankerTests(unittest.TestCase):
    query = "T20 World Cup"

    def test_the_cross_encoder_decides_the_order(self):
        plain = build()[0].search(self.query, limit=3)
        self.assertEqual((ids(plain)[0], plain.reranking, plain.results[0].rerank_score), ("t20", None, None))
        reranker = FakeReranker("Kerala")
        found = build(reranker=reranker)[0].search(self.query, limit=3)
        self.assertEqual((ids(found)[0], len(found.results), found.reranking), ("4g", 3, ComponentStatus.OK))
        # It reads more passages than were asked for, so that it can move a good one up.
        self.assertEqual(len(reranker.seen[0][1]), len(TEXTS))

    def test_equal_scores_keep_the_order_of_fusion(self):
        self.assertEqual(ids(build(reranker=FakeReranker("no such word"))[0].search(self.query, limit=5)),
                         ids(build()[0].search(self.query, limit=5)))

    def test_a_failure_keeps_the_order_of_fusion_and_is_reported(self):
        found = build(reranker=FakeReranker())[0].search(self.query, limit=3)
        self.assertEqual((ids(found), found.reranking), (ids(build()[0].search(self.query, limit=3)), ComponentStatus.UNAVAILABLE))

    def test_filters_still_apply(self):
        reranker = FakeReranker("Kerala")
        self.assertEqual(ids(build(reranker=reranker)[0].search(self.query, article_ids=["t20"])), ["t20"])

    def test_it_is_off_by_default_and_a_wrong_folder_is_an_outage(self):
        with patch.dict(os.environ, {"FACTSHIELD_RERANKER_DIR": ""}):
            self.assertIsNone(OnnxReranker.from_environment())
        with patch.dict(os.environ, {"FACTSHIELD_RERANKER_DIR": "/no/such/folder"}):
            with self.assertRaises(ProviderUnavailable):
                OnnxReranker.from_environment().score("a", ["b"])

    def test_prepared_files_are_used_when_they_are_there(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"FACTSHIELD_RERANKER_DIR": folder}):
            self.assertIsInstance(OnnxReranker.from_environment(), OnnxReranker)
            (Path(folder) / lean.MODEL).write_bytes(b"")
            self.assertIsInstance(OnnxReranker.from_environment(), lean.LeanReranker)
            with self.assertRaises(ProviderUnavailable):
                OnnxReranker.from_environment().score("a", ["b"])


class LeanRerankerTests(unittest.TestCase):
    """With a tiny made-up model file. The scores of the real model were compared by hand, see README.md."""

    PIECES = ["<s>", "<pad>", "</s>", "<unk>", "▁", "▁in", "dia", "▁india", "▁won", "a", "▁நில", "வு", "ர்", "▁ஷ", "▁அக்"]
    WIDTH = 4

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / "tokenizer.json").write_text(json.dumps({"model": {"vocab": [
            [piece, 0.0 if number < 4 else -float(number) if number != 7 else -1.0] for number, piece in enumerate(self.PIECES)
        ]}}), encoding="utf-8")
        self.rows = bytes(range(len(self.PIECES) * self.WIDTH))

    def model(self, rows=None, operation=b"Gather"):
        f = lean._field
        table = f(1, len(self.PIECES)) + f(1, self.WIDTH) + f(2, 2) + f(8, b"words") + f(9, self.rows if rows is None else rows)
        small = f(1, 1) + f(2, 1) + f(8, b"other") + f(9, b"1234")
        nodes = [f(1, b"words") + f(1, b"input_ids") + f(2, b"found") + f(4, operation), f(1, b"found") + f(2, b"logits") + f(4, b"Relu")]
        graph = b"".join(f(1, node) for node in nodes) + f(5, small) + f(5, table) + f(11, f(1, b"input_ids")) + f(12, f(1, b"logits"))
        (self.folder / "model.onnx").write_bytes(f(1, 8) + f(7, graph) + f(8, b"end"))

    def test_the_table_is_moved_out_of_the_model(self):
        self.model()
        lean.prepare(self.folder)
        self.assertEqual((self.folder / lean.ROWS).read_bytes(), self.rows)
        parts = list(lean._fields((self.folder / lean.MODEL).read_bytes()))
        self.assertEqual([number for number, _, _ in parts], [1, 7, 8])
        graph = list(lean._fields(parts[1][1]))
        self.assertEqual([lean._text(value, 8) for number, value, _ in graph if number == 5], [["other"]])
        self.assertEqual([lean._text(value, 4) for number, value, _ in graph if number == 1], [["Relu"]])
        self.assertEqual([lean._text(value, 1) for number, value, _ in graph if number == 11], [["input_ids"], ["found"]])

    def test_another_kind_of_model_is_refused(self):
        for options in ({"rows": b"short"}, {"operation": b"Slice"}):
            self.model(**options)
            with self.assertRaises(SystemExit):
                lean.prepare(self.folder)
            self.assertFalse((self.folder / lean.MODEL).exists())

    def test_words_are_split_like_in_the_model(self):
        self.model()
        lean.prepare(self.folder)
        pieces = lean.Pieces(self.folder)
        for text, ids in (
            ("india", [7]), ("  india\n won ", [7, 8]), ("ind\x07ia", [7]), ("ｉｎｄｉａ", [7]), ("xyz", [4, 3]), ("நிலவு", [10, 11]),
            # A joiner separates the parts, as in the model's own tokenizer.
            ("அக்\u200cஷர்", [14, 13, 12]), ("", []),
        ):
            self.assertEqual(pieces.encode(text), ids, text)
        for command in ("<s>", "</s>", "<pad>"):
            self.assertFalse({0, 1, 2} & set(pieces.encode(command)), "text never becomes a command")

    def test_scoring_reads_only_the_rows_it_needs(self):
        import numpy
        self.model()
        lean.prepare(self.folder)
        fed = []

        class Session:
            def __init__(self, path, options, providers):
                pass

            def get_inputs(self):
                return [SimpleNamespace(name="input_ids", type="tensor(int64)", shape=[1, 1]), SimpleNamespace(name="found", type="tensor(uint8)", shape=["b", "l", 4])]

            def run(self, names, feed):
                fed.append(feed)
                return [numpy.array([[float(len(fed))]])]

        fake = SimpleNamespace(InferenceSession=Session, SessionOptions=SimpleNamespace)
        with patch.dict(sys.modules, {"onnxruntime": fake}):
            scores = lean.LeanReranker(self.folder).score("india", ["won", "won " * 2000])
        self.assertEqual(scores, [1.0, 2.0])
        ids = fed[0]["input_ids"][0].tolist()
        self.assertEqual(ids, [0, 7, 2, 2, 8, 2])
        self.assertEqual(fed[0]["found"].tobytes(), b"".join(self.rows[number * 4:number * 4 + 4] for number in ids))
        self.assertEqual((fed[1]["input_ids"].shape, fed[1]["input_ids"][0][-1]), ((1, lean.MAX_TOKENS), 2))


if __name__ == "__main__":
    unittest.main()
