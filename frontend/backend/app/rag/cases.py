"""Saved investigations, comparisons, conversations, share links and running jobs, separated by workspace.

Every read and write needs the owner. A record of another workspace behaves as if it did not
exist, so its id reveals nothing. Quotes are saved with the record and survive the article cache.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from app.database import Database, open_database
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
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, request TEXT NOT NULL, request_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'DONE', 'FAILED')), stage TEXT NOT NULL,
    created_at REAL NOT NULL, finished_at REAL, attempts INTEGER NOT NULL, worker TEXT, lease_until REAL,
    result_id TEXT, error TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS jobs_active ON jobs(owner, request_hash) WHERE status IN ('QUEUED', 'RUNNING');
CREATE TABLE IF NOT EXISTS job_requests (
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, number INTEGER NOT NULL, prompt_hash TEXT NOT NULL,
    answer TEXT, PRIMARY KEY (job_id, number)
);
PRAGMA user_version = 1;
"""


class ConversationFull(Exception):
    """The investigation has reached its question limit."""


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(16)}"


class CaseStore:
    def __init__(
        self, database: Database | Path | str = ":memory:", limits: CaseLimits = CaseLimits(),
        clock: Callable[[], float] = time.time,
    ):
        self.limits, self.clock = limits, clock
        self.database = self._db = open_database(database, _SCHEMA)

    def save(self, owner: str, item: SavedInvestigation | Comparison) -> None:
        if isinstance(item, Comparison):
            kind, verdict, claims, sources = "comparison", None, 0, 2
        else:
            verdict = item.report.verdict.value if item.report.verdict else None
            kind, claims, sources = "investigation", len(item.report.claims), len(item.report.sources)
        now = self.clock()
        with self._db.transaction() as run:
            run(
                "INSERT INTO cases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (item.id, owner, kind, now, item.title, verdict, claims, sources, item.model_dump_json()),
            )
            run("DELETE FROM cases WHERE created_at <= ?", (now - self.limits.keep_seconds,))
            run(
                "DELETE FROM cases WHERE owner = ? AND id NOT IN (SELECT id FROM cases WHERE owner = ? "
                "ORDER BY created_at DESC, id LIMIT ?)", (owner, owner, self.limits.max_per_owner),
            )
            run("DELETE FROM shares WHERE expires_at <= ?", (now,))

    def _data(self, owner: str, case_id: str, kind: str) -> str | None:
        with self._db.transaction() as run:
            row = run(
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
        with self._db.transaction() as run:
            rows = run(
                "SELECT id, kind, created_at, title, verdict, claims, sources, EXISTS (SELECT 1 FROM shares "
                "WHERE case_id = cases.id AND expires_at > ?) FROM cases WHERE owner = ? "
                "ORDER BY created_at DESC, id LIMIT ? OFFSET ?", (self.clock(), owner, limit, offset),
            ).fetchall()
        return [
            CaseSummary(
                id=row[0], kind=row[1], created_at=iso(row[2]), title=row[3], verdict=row[4], claims=row[5],
                sources=row[6], shared=bool(row[7]),
            ) for row in rows
        ]

    def delete(self, owner: str, case_id: str) -> bool:
        """Also deletes its conversation and share link."""
        with self._db.transaction() as run:
            return bool(run("DELETE FROM cases WHERE id = ? AND owner = ?", (case_id, owner)).rowcount)

    def delete_all(self, owner: str) -> None:
        with self._db.transaction() as run:
            run("DELETE FROM cases WHERE owner = ?", (owner,))
            run("DELETE FROM jobs WHERE owner = ?", (owner,))

    # Conversation

    def exchanges(self, owner: str, case_id: str) -> list[Exchange]:
        with self._db.transaction() as run:
            rows = run(
                "SELECT exchanges.data FROM exchanges JOIN cases ON cases.id = case_id "
                "WHERE case_id = ? AND owner = ? ORDER BY number", (case_id, owner),
            ).fetchall()
        return [Exchange.model_validate_json(row[0]) for row in rows]

    def add_exchange(self, owner: str, case_id: str, exchange: Exchange) -> bool:
        with self._db.transaction() as run:
            if len(self.exchanges(owner, case_id)) >= self.limits.max_questions:
                raise ConversationFull
            return bool(run(
                "INSERT INTO exchanges (case_id, data) SELECT id, CAST(? AS TEXT) FROM cases WHERE id = ? AND owner = ?",
                (exchange.model_dump_json(), case_id, owner),
            ).rowcount)

    # Sharing. Only the hash of a link is stored, so it can be shown once and replaced, but not read back.

    def share(self, owner: str, case_id: str, kind: str = "investigation") -> ShareLink | None:
        token, expires = secrets.token_urlsafe(32), self.clock() + self.limits.share_seconds
        with self._db.transaction() as run:
            created = run(
                "INSERT INTO shares SELECT CAST(? AS TEXT), id, CAST(? AS DOUBLE PRECISION) FROM cases "
                "WHERE id = ? AND owner = ? AND kind = ? ON CONFLICT (case_id) "
                "DO UPDATE SET token_hash = excluded.token_hash, expires_at = excluded.expires_at",
                (_hash(token), expires, case_id, owner, kind),
            ).rowcount
        return ShareLink(token=token, expires_at=iso(expires)) if created else None

    def unshare(self, owner: str, case_id: str) -> None:
        with self._db.transaction() as run:
            run(
                "DELETE FROM shares WHERE case_id IN (SELECT id FROM cases WHERE id = ? AND owner = ?)", (case_id, owner)
            )

    def _shared_data(self, token: str, kind: str) -> str | None:
        with self._db.transaction() as run:
            row = run(
                "SELECT data FROM cases JOIN shares ON case_id = cases.id WHERE token_hash = ? AND expires_at > ? AND kind = ?",
                (_hash(token), self.clock(), kind),
            ).fetchone()
        return row[0] if row else None

    def shared(self, token: str) -> SavedInvestigation | None:
        data = self._shared_data(token, "investigation")
        return SavedInvestigation.model_validate_json(data) if data else None

    def shared_comparison(self, token: str) -> Comparison | None:
        data = self._shared_data(token, "comparison")
        return Comparison.model_validate_json(data) if data else None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def iso(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).isoformat()
