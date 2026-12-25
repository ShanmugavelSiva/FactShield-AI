"""SQLite storage for articles and passages, with BM25 search.

SQLite is the only source of truth. The vector index can always be rebuilt from it.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path
from typing import Callable, Iterable

from app.rag.config import IngestLimits
from app.rag.models import Article, Chunk, ExtractionStatus

_SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    article_id TEXT PRIMARY KEY, content_hash TEXT, saved_at REAL NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS articles_hash ON articles(content_hash);
CREATE TABLE IF NOT EXISTS article_urls (url TEXT PRIMARY KEY, article_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chunks (
    number INTEGER PRIMARY KEY, chunk_id TEXT UNIQUE NOT NULL, article_id TEXT NOT NULL,
    publisher TEXT, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_article ON chunks(article_id);
-- Marks (M*) are part of a word. The default setting splits Tamil words at every vowel sign.
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(body, tokenize = "unicode61 categories 'L* N* Co M*'");
-- Tamil adds endings to words, so it is matched by three-letter pieces instead of whole words.
CREATE VIRTUAL TABLE IF NOT EXISTS pieces USING fts5(body, tokenize = 'trigram');
"""
_STOP_WORDS = frozenset(
    "a an and are as at be been by for from had has have in is it its of on or that the their this to was were will with".split()
)
_TOKEN = re.compile(r"[^\s\"“”‘’()\[\]{}<>,;:!?।…|]+")


def _is_latin(word: str) -> bool:
    return all(not char.isalpha() or "LATIN" in unicodedata.name(char, "") for char in word)


def query_terms(query: str) -> tuple[list[str], list[str]]:
    """Return (whole words, three-letter pieces). Numbers and names such as T20 are always kept."""
    tokens = [token.strip(".'-–—/&*#%") for token in _TOKEN.findall(unicodedata.normalize("NFC", query))]
    tokens = [token for token in dict.fromkeys(tokens) if any(char.isalnum() for char in token)]
    words = [token for token in tokens if token.casefold() not in _STOP_WORDS] or tokens
    pieces = [
        token[index:index + 3] for token in words if not _is_latin(token) for index in range(len(token) - 2)
    ]
    return words, list(dict.fromkeys(pieces))


def keyword_coverage(query: str, text: str) -> float:
    """Return the share of the query's words found in the text, ignoring Tamil word endings."""
    words, _ = query_terms(query)
    text = unicodedata.normalize("NFC", text).casefold()
    found = 0
    for word in (word.casefold() for word in words):
        pieces = [word[index:index + 3] for index in range(len(word) - 2)]
        if _is_latin(word) or not pieces:
            found += bool(re.search(rf"(?<![^\W_]){re.escape(word)}(?![^\W_])", text))
        else:
            found += sum(piece in text for piece in pieces) >= 0.6 * len(pieces)
    return found / len(words) if words else 0.0


class EvidenceStore:
    def __init__(
        self, path: Path | str = ":memory:", limits: IngestLimits = IngestLimits(),
        clock: Callable[[], float] = time.time,
    ):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._limits, self._clock = limits, clock
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(_SCHEMA)
        # Called with the ids of deleted passages, so that other indexes can forget them too.
        self.on_delete: Callable[[list[str]], None] = lambda chunk_ids: None

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __del__(self):
        if hasattr(self, "_db"):
            self._db.close()

    # Articles

    def save(self, article: Article) -> None:
        """Store an article. Its old passages are dropped if the text changed."""
        removed: list[str] = []
        with self._lock, self._db:
            old = self._db.execute(
                "SELECT content_hash FROM articles WHERE article_id = ?", (article.article_id,)
            ).fetchone()
            if old and old[0] and not article.content_hash:
                # A failed refresh must not erase evidence that was read successfully before.
                return
            if old and old[0] != article.content_hash:
                removed += self._delete([article.article_id])
            now = self._clock()
            self._db.execute(
                "INSERT OR REPLACE INTO articles VALUES (?, ?, ?, ?)",
                (article.article_id, article.content_hash, now, article.model_dump_json()),
            )
            self._db.executemany(
                "INSERT OR REPLACE INTO article_urls VALUES (?, ?)",
                {(url, article.article_id) for url in (article.original_url, article.final_url, article.canonical_url) if url},
            )
            expired = self._db.execute(
                "SELECT article_id FROM articles WHERE saved_at <= ? UNION SELECT article_id FROM "
                "(SELECT article_id FROM articles ORDER BY saved_at DESC, rowid DESC LIMIT -1 OFFSET ?)",
                (now - self._limits.keep_seconds, self._limits.max_articles),
            ).fetchall()
            removed += self._delete([row[0] for row in expired])
        if removed:
            self.on_delete(removed)

    def _delete(self, article_ids: Iterable[str]) -> list[str]:
        removed: list[str] = []
        for article_id in article_ids:
            rows = self._db.execute("SELECT number, chunk_id FROM chunks WHERE article_id = ?", (article_id,)).fetchall()
            for number, chunk_id in rows:
                self._db.execute("DELETE FROM words WHERE rowid = ?", (number,))
                self._db.execute("DELETE FROM pieces WHERE rowid = ?", (number,))
                removed.append(chunk_id)
            for table in ("chunks", "article_urls", "articles"):
                self._db.execute(f"DELETE FROM {table} WHERE article_id = ?", (article_id,))
        return removed

    def _load(self, article_id: str, max_age: float) -> Article | None:
        with self._lock:
            row = self._db.execute(
                "SELECT data FROM articles WHERE article_id = ? AND saved_at > ?", (article_id, self._clock() - max_age)
            ).fetchone()
        return Article.model_validate_json(row[0]) if row else None

    def get(self, article_id: str) -> Article | None:
        return self._load(article_id, self._limits.keep_seconds)

    def find_full_text(self, url: str) -> Article | None:
        """Return a recently fetched full article for this URL."""
        with self._lock:
            row = self._db.execute("SELECT article_id FROM article_urls WHERE url = ?", (url,)).fetchone()
        article = self._load(row[0], self._limits.fresh_seconds) if row else None
        return article if article and article.extraction_status is ExtractionStatus.FULL_ARTICLE else None

    def find_duplicate(self, article: Article) -> str | None:
        """Return the id of an earlier article with the same text."""
        if not article.content_hash:
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT data FROM articles WHERE content_hash = ? AND article_id != ? ORDER BY rowid LIMIT 1",
                (article.content_hash, article.article_id),
            ).fetchone()
        if not row:
            return None
        other = Article.model_validate_json(row[0])
        return other.duplicate_of if other.duplicate_of not in {None, article.article_id} else other.article_id

    # Passages

    def add_chunks(self, chunks: list[Chunk]) -> list[Chunk]:
        """Store passages and return those that were new."""
        added = []
        with self._lock, self._db:
            for chunk in chunks:
                cursor = self._db.execute(
                    "INSERT OR IGNORE INTO chunks (chunk_id, article_id, publisher, data) VALUES (?, ?, ?, ?)",
                    (chunk.chunk_id, chunk.article_id, chunk.publisher, chunk.model_dump_json()),
                )
                if cursor.rowcount:
                    body = unicodedata.normalize("NFC", chunk.chunk_text)
                    for table in ("words", "pieces"):
                        self._db.execute(f"INSERT INTO {table} (rowid, body) VALUES (?, ?)", (cursor.lastrowid, body))
                    added.append(chunk)
        return added

    def passage_count(self, article_id: str) -> int:
        with self._lock:
            return self._db.execute("SELECT count(*) FROM chunks WHERE article_id = ?", (article_id,)).fetchone()[0]

    def get_chunks(self, chunk_ids: Iterable[str]) -> dict[str, Chunk]:
        ids = list(chunk_ids)
        with self._lock:
            rows = self._db.execute(
                f"SELECT chunk_id, data FROM chunks WHERE chunk_id IN ({','.join('?' * len(ids))})", ids
            ).fetchall()
        return {chunk_id: Chunk.model_validate_json(data) for chunk_id, data in rows}

    def chunk_count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT count(*) FROM chunks").fetchone()[0]

    def chunk_ids(self) -> list[str]:
        with self._lock:
            return [row[0] for row in self._db.execute("SELECT chunk_id FROM chunks ORDER BY number")]

    def keyword_search(
        self, query: str, limit: int, article_ids: list[str] | None = None, publisher: str | None = None
    ) -> list[tuple[str, float]]:
        """Return (chunk id, BM25 score), best first.

        Tamil and other non-Latin words are matched by pieces, everything else by whole word.
        A mixed query gives two lists. They are merged by rank, because the many pieces of a
        Tamil word would otherwise outweigh an exact match such as "T20".
        """
        words, pieces = query_terms(query)
        latin = [word for word in words if _is_latin(word)]
        scores: dict[str, float] = {}
        merged: dict[str, float] = {}
        # Without pieces (very short words), fall back to matching whole words.
        for table, terms in (("words", latin if pieces else words), ("pieces", pieces)):
            for rank, (chunk_id, score) in enumerate(self._match(table, terms, limit, article_ids, publisher), 1):
                scores[chunk_id] = scores.get(chunk_id, 0.0) + score
                merged[chunk_id] = merged.get(chunk_id, 0.0) + 1 / (60 + rank)
        return [(key, scores[key]) for key in sorted(merged, key=lambda key: (-merged[key], key))[:limit]]

    def _match(self, table, terms, limit, article_ids, publisher) -> list[tuple[str, float]]:
        if not terms or article_ids == []:
            return []
        # Quoting makes every term plain text, so a query cannot use FTS5 operators.
        values: list = [" OR ".join('"' + term.replace('"', '""') + '"' for term in terms)]
        where = ""
        if article_ids is not None:
            where += f" AND chunks.article_id IN ({','.join('?' * len(article_ids))})"
            values += article_ids
        if publisher is not None:
            where += " AND chunks.publisher = ?"
            values.append(publisher)
        with self._lock:
            return self._db.execute(
                f"SELECT chunks.chunk_id, -bm25({table}) FROM {table} JOIN chunks ON chunks.number = {table}.rowid "
                f"WHERE {table} MATCH ?{where} ORDER BY bm25({table}), chunks.chunk_id LIMIT ?",
                (*values, limit),
            ).fetchall()
