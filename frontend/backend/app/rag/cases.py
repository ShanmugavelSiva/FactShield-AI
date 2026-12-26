"""Saved investigations, comparisons, conversations and share links, separated by workspace.

Every read and write needs the owner. A record of another workspace behaves as if it did not
exist, so its id reveals nothing. Quotes are saved with the record and survive the article cache.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from app.rag.config import CaseLimits
from app.rag.models import CaseSummary, Comparison, Exchange, SavedInvestigation, ShareLink

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('investigation', 'comparison')),
    created_at REAL NOT NULL, title TEXT NOT NULL, verdict TEXT, claims INTEGER NOT NULL, sources INTEGER NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS cases_owner ON cases(owner, created_at DESC);
CREATE TABLE IF NOT EXISTS exchanges (
    number INTEGER PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS exchanges_case ON exchanges(case_id, number);
CREATE TABLE IF NOT EXISTS shares (
    token_hash TEXT PRIMARY KEY, case_id TEXT NOT NULL UNIQUE REFERENCES cases(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL
);
PRAGMA user_version = 1;
"""


class ConversationFull(Exception):
    """The investigation has reached its question limit."""


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(16)}"


class CaseStore:
    def __init__(
        self, path: Path | str = ":memory:", limits: CaseLimits = CaseLimits(), clock: Callable[[], float] = time.time
    ):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.limits, self._clock, self._lock = limits, clock, threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_SCHEMA)

    def __del__(self):
        if hasattr(self, "_db"):
            self._db.close()

    def save(self, owner: str, item: SavedInvestigation | Comparison) -> None:
        if isinstance(item, Comparison):
            kind, verdict, claims, sources = "comparison", None, 0, 2
        else:
            verdict = item.report.verdict.value if item.report.verdict else None
            kind, claims, sources = "investigation", len(item.report.claims), len(item.report.sources)
        now = self._clock()
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO cases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (item.id, owner, kind, now, item.title, verdict, claims, sources, item.model_dump_json()),
            )
            self._db.execute("DELETE FROM cases WHERE created_at <= ?", (now - self.limits.keep_seconds,))
            self._db.execute(
                "DELETE FROM cases WHERE id IN (SELECT id FROM cases WHERE owner = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?)", (owner, self.limits.max_per_owner),
            )
            self._db.execute("DELETE FROM shares WHERE expires_at <= ?", (now,))

    def _data(self, owner: str, case_id: str, kind: str) -> str | None:
        with self._lock:
            row = self._db.execute(
                "SELECT data FROM cases WHERE id = ? AND owner = ? AND kind = ?", (case_id, owner, kind)
            ).fetchone()
        return row[0] if row else None

    def investigation(self, owner: str, case_id: str) -> SavedInvestigation | None:
        data = self._data(owner, case_id, "investigation")
        return SavedInvestigation.model_validate_json(data) if data else None

    def comparison(self, owner: str, case_id: str) -> Comparison | None:
        data = self._data(owner, case_id, "comparison")
        return Comparison.model_validate_json(data) if data else None

    def list(self, owner: str, limit: int = 50, offset: int = 0) -> list[CaseSummary]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, kind, created_at, title, verdict, claims, sources, EXISTS (SELECT 1 FROM shares "
                "WHERE case_id = cases.id AND expires_at > ?) FROM cases WHERE owner = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?", (self._clock(), owner, limit, offset),
            ).fetchall()
        return [
            CaseSummary(
                id=row[0], kind=row[1], created_at=_iso(row[2]), title=row[3], verdict=row[4], claims=row[5],
                sources=row[6], shared=bool(row[7]),
            ) for row in rows
        ]

    def delete(self, owner: str, case_id: str) -> bool:
        """Also deletes its conversation and share link."""
        with self._lock, self._db:
            return bool(self._db.execute("DELETE FROM cases WHERE id = ? AND owner = ?", (case_id, owner)).rowcount)

    # Conversation

    def exchanges(self, owner: str, case_id: str) -> list[Exchange]:
        with self._lock:
            rows = self._db.execute(
                "SELECT exchanges.data FROM exchanges JOIN cases ON cases.id = case_id "
                "WHERE case_id = ? AND owner = ? ORDER BY number", (case_id, owner),
            ).fetchall()
        return [Exchange.model_validate_json(row[0]) for row in rows]

    def add_exchange(self, owner: str, case_id: str, exchange: Exchange) -> bool:
        with self._lock, self._db:
            if len(self.exchanges(owner, case_id)) >= self.limits.max_questions:
                raise ConversationFull
            return bool(self._db.execute(
                "INSERT INTO exchanges (case_id, data) SELECT id, ? FROM cases WHERE id = ? AND owner = ?",
                (exchange.model_dump_json(), case_id, owner),
            ).rowcount)

    # Sharing. Only the hash of a link is stored, so it can be shown once and replaced, but not read back.

    def share(self, owner: str, case_id: str) -> ShareLink | None:
        token, expires = secrets.token_urlsafe(32), self._clock() + self.limits.share_seconds
        with self._lock, self._db:
            created = self._db.execute(
                "INSERT OR REPLACE INTO shares SELECT ?, id, ? FROM cases "
                "WHERE id = ? AND owner = ? AND kind = 'investigation'", (_hash(token), expires, case_id, owner),
            ).rowcount
        return ShareLink(token=token, expires_at=_iso(expires)) if created else None

    def unshare(self, owner: str, case_id: str) -> None:
        with self._lock, self._db:
            self._db.execute(
                "DELETE FROM shares WHERE case_id IN (SELECT id FROM cases WHERE id = ? AND owner = ?)", (case_id, owner)
            )

    def shared(self, token: str) -> SavedInvestigation | None:
        with self._lock:
            row = self._db.execute(
                "SELECT data FROM cases JOIN shares ON case_id = cases.id WHERE token_hash = ? AND expires_at > ?",
                (_hash(token), self._clock()),
            ).fetchone()
        return SavedInvestigation.model_validate_json(row[0]) if row else None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).isoformat()
