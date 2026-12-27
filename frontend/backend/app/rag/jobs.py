"""Investigations that run in the background, so that no web request has to stay open for minutes.

Every job is a row in the same database as the investigations. A worker thread claims a job for a
short time and keeps renewing the claim. If the server stops, the claim runs out and the job is
started once more, by whichever server is running then. After that it is reported as failed.

Gemini requests cost quota, so each one is recorded before it is sent, and its answer when it arrives.
A job that is started again uses the saved answers. If it is not known whether Gemini has answered, the
job is reported as failed and the visitor decides, because nobody can ask Google whether a request counted.
"""

from __future__ import annotations

import hashlib
import json
import threading
from typing import Callable

from fastapi import HTTPException

from app.database import DatabaseUnavailable, IntegrityError
from app.rag.cases import CaseStore, iso, new_id
from app.rag.config import JobLimits
from app.rag.models import InvestigationRequest, Job, JobStage, JobStatus, SavedInvestigation

_COLUMNS = "id, created_at, status, stage, result_id, error"
_CLAIMABLE = "(status = 'QUEUED' OR status = 'RUNNING' AND lease_until <= ?)"
INTERRUPTED = "The server was restarted twice while this investigation was running. Please start it again."
NOT_REPEATED = (
    "The server was restarted after Gemini had been asked. To protect the request quota, Gemini was not asked again. "
    "Please start the investigation again."
)


class QueueFull(Exception):
    """Too many investigations are waiting. `own` is true if they all belong to this visitor."""

    def __init__(self, own: bool):
        super().__init__("queue full")
        self.own = own


class JobLost(Exception):
    """The job was deleted, or another worker has it now."""


class RequestNotRepeated(Exception):
    """An earlier start of this job may have used this Gemini request already."""


class JobStore:
    def __init__(self, cases: CaseStore, limits: JobLimits = JobLimits(), clock: Callable[[], float] | None = None):
        # The same database object, so that a result and the end of its job are saved together.
        self._cases, self._db, self.limits, self._clock = cases, cases.database, limits, clock or cases.clock

    def submit(self, owner: str, request: InvestigationRequest) -> Job:
        """Queue an investigation. The same request, sent again while it is waiting or running, is the same job."""
        text, now = request.model_dump_json(), self._clock()
        key = hashlib.sha256(text.encode()).hexdigest()
        try:
            with self._db.transaction() as run:
                run("DELETE FROM jobs WHERE finished_at <= ?", (now - self.limits.keep_seconds,))
                same = self._active(owner, key)
                if same:
                    return same
                active = run("SELECT owner FROM jobs WHERE status IN ('QUEUED', 'RUNNING')").fetchall()
                own = sum(row[0] == owner for row in active)
                if own >= self.limits.per_owner or len(active) >= self.limits.everyone:
                    raise QueueFull(own >= self.limits.per_owner)
                job_id = new_id("job")
                run(
                    "INSERT INTO jobs (id, owner, request, request_hash, status, stage, created_at, attempts) "
                    "VALUES (?, ?, ?, ?, 'QUEUED', 'WAITING', ?, 0)", (job_id, owner, text, key, now),
                )
        except IntegrityError:  # the same request arrived at another server in this moment
            same = self._active(owner, key)
            if same:
                return same
            raise
        return self.get(owner, job_id)

    def _active(self, owner: str, key: str) -> Job | None:
        return self._one("owner = ? AND request_hash = ? AND status IN ('QUEUED', 'RUNNING')", owner, key)

    def get(self, owner: str, job_id: str) -> Job | None:
        return self._one("owner = ? AND id = ?", owner, job_id)

    def _one(self, condition: str, *values) -> Job | None:
        with self._db.transaction() as run:
            row = run(f"SELECT {_COLUMNS} FROM jobs WHERE {condition}", values).fetchone()
        return Job(id=row[0], created_at=iso(row[1]), status=row[2], stage=row[3], result_id=row[4], error=row[5]) if row else None

    def unfinished(self) -> bool:
        with self._db.transaction() as run:
            return run("SELECT 1 FROM jobs WHERE status IN ('QUEUED', 'RUNNING') LIMIT 1").fetchone() is not None

    # For workers. Every change names the worker, so one that lost its claim cannot change anything.

    def claim(self, worker: str) -> tuple[str, str, InvestigationRequest] | None:
        """Take the oldest job that nobody is working on. Returns its id, its owner and the request."""
        now = self._clock()
        with self._db.transaction() as run:
            run(
                "UPDATE jobs SET status = 'FAILED', error = ?, request = '', finished_at = ? "
                "WHERE status = 'RUNNING' AND lease_until <= ? AND attempts >= ?", (INTERRUPTED, now, now, self.limits.attempts),
            )
            run("DELETE FROM job_requests WHERE job_id IN (SELECT id FROM jobs WHERE status = 'FAILED')")
            row = run(
                f"SELECT id, owner, request FROM jobs WHERE {_CLAIMABLE} ORDER BY created_at, id LIMIT 1", (now,)
            ).fetchone()
            # The condition is repeated: between the two commands another server may have taken the job.
            if row and run(
                f"UPDATE jobs SET status = 'RUNNING', worker = ?, lease_until = ?, attempts = attempts + 1 WHERE id = ? AND {_CLAIMABLE}",
                (worker, now + self.limits.lease_seconds, row[0], now),
            ).rowcount:
                return row[0], row[1], InvestigationRequest.model_validate_json(row[2])
        return None

    def renew(self, job_id: str, worker: str, stage: JobStage | None = None) -> bool:
        with self._db.transaction() as run:
            return bool(run(
                "UPDATE jobs SET lease_until = ?, stage = coalesce(CAST(? AS TEXT), stage) "
                "WHERE id = ? AND worker = ? AND status = 'RUNNING'",
                (self._clock() + self.limits.lease_seconds, stage and stage.value, job_id, worker),
            ).rowcount)

    def begin_request(self, job_id: str, worker: str, number: int, prompt: str) -> str | None:
        """Record that a Gemini request is about to be sent. Returns the saved answer if there is one already."""
        key = hashlib.sha256(prompt.encode()).hexdigest()
        with self._db.transaction() as run:
            if not self.renew(job_id, worker):
                raise JobLost
            row = run("SELECT prompt_hash, answer FROM job_requests WHERE job_id = ? AND number = ?", (job_id, number)).fetchone()
            if row is None:
                run("INSERT INTO job_requests (job_id, number, prompt_hash) VALUES (?, ?, ?)", (job_id, number, key))
                return None
        # Other articles were found this time: the saved answer is about sentences that are not there.
        if row[1] is None or row[0] != key:
            raise RequestNotRepeated
        return row[1]

    def save_answer(self, job_id: str, worker: str, number: int, answer: object) -> None:
        with self._db.transaction() as run:
            if not self.renew(job_id, worker):
                raise JobLost
            run("UPDATE job_requests SET answer = ? WHERE job_id = ? AND number = ?", (json.dumps(answer), job_id, number))

    def finish(self, job_id: str, worker: str, owner: str, result: SavedInvestigation) -> bool:
        """Save the result, unless the job is gone, for example because the account was deleted."""
        with self._db.transaction() as run:
            if not self._end(run, job_id, worker, "DONE", result.id, None):
                return False
            self._cases.save(owner, result)
        return True

    def fail(self, job_id: str, worker: str, error: str) -> bool:
        with self._db.transaction() as run:
            return self._end(run, job_id, worker, "FAILED", None, error)

    def _end(self, run, job_id: str, worker: str, status: str, result_id: str | None, error: str | None) -> bool:
        # The submitted text and the answers are not needed any more, so they are not kept here.
        ended = bool(run(
            "UPDATE jobs SET status = ?, result_id = ?, error = ?, request = '', finished_at = ? "
            "WHERE id = ? AND worker = ? AND status = 'RUNNING'", (status, result_id, error, self._clock(), job_id, worker),
        ).rowcount)
        if ended:
            run("DELETE FROM job_requests WHERE job_id = ?", (job_id,))
        return ended


class JobProgress:
    """What an investigation reports while it runs as a job."""

    def __init__(self, jobs: JobStore, job_id: str, worker: str):
        self._jobs, self._id, self._worker, self._requests = jobs, job_id, worker, 0

    def __call__(self, stage: JobStage) -> None:
        # Asked before each step, so a deleted job uses no more searches or Gemini requests.
        if not self._jobs.renew(self._id, self._worker, stage):
            raise JobLost

    def ask(self, prompt: str, send: Callable[[str], object]) -> object:
        """Send a Gemini request, unless an earlier start of this job has sent it."""
        self._requests += 1
        saved = self._jobs.begin_request(self._id, self._worker, self._requests, prompt)
        if saved is not None:
            return json.loads(saved)
        answer = send(prompt)
        try:
            self._jobs.save_answer(self._id, self._worker, self._requests, answer)
        except DatabaseUnavailable:
            pass  # the answer is used now. If the server stops too, the job is reported as failed.
        return answer


class JobRunner:
    """A few threads that work through the queue. They use the database only while there are jobs."""

    def __init__(
        self, jobs: JobStore, investigate: Callable[[InvestigationRequest, JobProgress], SavedInvestigation],
        slots: threading.Semaphore, workers: int = 2, poll_seconds: float = 5,
    ):
        self.jobs, self._investigate, self._slots, self._workers, self._poll = jobs, investigate, slots, workers, poll_seconds
        self._changed, self._signals, self._stopped = threading.Condition(), 0, False
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        """Also continues what an earlier server left behind."""
        with self._changed:
            if not self._threads:
                self._threads = [threading.Thread(target=self._loop, name=f"job-{n}", daemon=True) for n in range(self._workers)]
                for thread in self._threads:
                    thread.start()

    def stop(self, timeout: float = 10) -> None:
        with self._changed:
            self._stopped = True
            self._changed.notify_all()
        for thread in self._threads:
            thread.join(timeout)

    def submit(self, owner: str, request: InvestigationRequest) -> Job:
        job = self.jobs.submit(owner, request)
        self.start()
        with self._changed:
            self._signals += 1
            self._changed.notify_all()
        return job

    def _loop(self) -> None:
        while not self._stopped:
            seen, wait = self._signals, None
            try:
                with self._slots:  # shared with the direct endpoint, because each investigation needs much memory
                    if self.run_next():
                        continue
                if self.jobs.unfinished():
                    wait = self._poll  # another worker has it. If that one stops, its claim runs out.
            except Exception as error:
                print(f"Background jobs are waiting: {type(error).__name__}")
                wait = self._poll * 3
            with self._changed:
                self._changed.wait_for(lambda: self._stopped or self._signals != seen, wait)

    def run_next(self) -> bool:
        """Run one job. Returns False if there is none."""
        worker = new_id("worker")
        claimed = self.jobs.claim(worker)
        if claimed is None:
            return False
        job_id, owner, request = claimed
        ended = threading.Event()

        def keep() -> None:
            while not ended.wait(self.jobs.limits.lease_seconds / 4):
                try:
                    self.jobs.renew(job_id, worker)
                except DatabaseUnavailable:
                    pass  # tried again shortly

        keeper = threading.Thread(target=keep, daemon=True)
        keeper.start()
        try:
            result = self._investigate(request, JobProgress(self.jobs, job_id, worker))
            self.jobs.finish(job_id, worker, owner, result)
        except JobLost:
            pass
        except RequestNotRepeated:
            self.jobs.fail(job_id, worker, NOT_REPEATED)
        except DatabaseUnavailable:
            raise
        except HTTPException as error:  # written for visitors, as in the direct endpoint
            self.jobs.fail(job_id, worker, str(error.detail))
        except Exception as error:
            print(f"Background investigation failed: {type(error).__name__}")
            self.jobs.fail(job_id, worker, "The investigation failed because of an internal error.")
        finally:
            ended.set()
            keeper.join()
        return True
