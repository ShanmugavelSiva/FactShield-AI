"""Background investigations: the endpoints and the worker. The rules of the queue itself are in
test_storage.py, where they run on SQLite and on PostgreSQL. Nothing here uses the internet."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import limits
from app.database import DatabaseUnavailable
from app.limits import limiter
from app.rag import router as rag_router
from app.rag.cases import CaseStore
from app.rag.config import JobLimits
from app.rag.jobs import NOT_REPEATED, JobLost, JobRunner, JobStore
from app.rag.models import InvestigationRequest, JobStage
from tests.test_assessment import CLAIM, WON, FakeGemini, FakeIngestor, found, hit
from tests.test_interactive import case

ME, YOU = {"X-Workspace-Key": "a" * 40}, {"X-Workspace-Key": "b" * 40}


def wait_until(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("it did not happen in time")


class JobCase(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.addCleanup(limiter.reset)
        quiet = contextlib.redirect_stdout(io.StringIO())
        self.printed = quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.cases, self.runs, self.slots = CaseStore(), [], threading.BoundedSemaphore(2)
        self.investigate = lambda request, progress: case()

    def runner(self, cases=None, limits=JobLimits(), **options):
        def investigate(request, progress):
            self.runs.append(request.text)
            return self.investigate(request, progress)

        runner = JobRunner(JobStore(cases or self.cases, limits), investigate, self.slots, poll_seconds=0.02, **options)
        self.addCleanup(runner.stop)
        return runner

    def client(self, runner):
        app = FastAPI()
        app.include_router(rag_router.router)
        app.dependency_overrides[rag_router.get_runner] = lambda: runner
        app.dependency_overrides[rag_router.get_cases] = lambda: self.cases
        return TestClient(app)

    def ended(self, client, job_id):
        return wait_until(lambda: (job := client.get(f"/evidence/v2/jobs/{job_id}", headers=ME).json())["status"] in ("DONE", "FAILED") and job)


class EndpointTests(JobCase):
    def test_start_follow_and_open(self):
        going, client = threading.Event(), self.client(self.runner())

        def investigate(request, progress):
            progress(JobStage.SEARCHING)
            going.wait(5)
            return case()

        self.investigate = investigate
        reply = client.post("/evidence/v2/jobs", json={"text": CLAIM}, headers=ME)
        self.assertEqual(reply.status_code, 202)
        job_id = reply.json()["id"]
        path = f"/evidence/v2/jobs/{job_id}"
        job = wait_until(lambda: (now := client.get(path, headers=ME).json())["stage"] == "SEARCHING" and now)
        self.assertEqual((job["status"], job["result_id"]), ("RUNNING", None))
        # Sent again while it is running, for example by a second click: the same job.
        self.assertEqual(client.post("/evidence/v2/jobs", json={"text": CLAIM}, headers=ME).json()["id"], job_id)
        self.assertEqual([client.get(path, headers=who).status_code for who in (YOU, {})], [404, 401])
        going.set()
        job = self.ended(client, job_id)
        self.assertEqual((job["status"], job["error"]), ("DONE", None))
        self.assertEqual(client.get(f"/evidence/v2/investigations/{job['result_id']}", headers=ME).status_code, 200)
        self.assertEqual(client.get(f"/evidence/v2/investigations/{job['result_id']}", headers=YOU).status_code, 404)
        self.assertEqual(self.runs, [CLAIM])

    def test_bad_requests_and_a_key(self):
        client = self.client(self.runner())
        for body in ({}, {"text": "a", "url": "b"}, {"text": "a" * 9000}):
            self.assertEqual(client.post("/evidence/v2/jobs", json=body, headers=ME).status_code, 422)
        self.assertEqual(client.post("/evidence/v2/jobs", json={"text": CLAIM}).status_code, 401)
        self.assertEqual(self.runs, [])

    def test_the_queue_is_limited(self):
        going = threading.Event()
        self.addCleanup(going.set)
        self.investigate = lambda request, progress: going.wait(5) and case()
        client = self.client(self.runner(limits=JobLimits(per_owner=2, everyone=3)))
        codes = [client.post("/evidence/v2/jobs", json={"text": f"Claim {n}"}, headers=who) for n, who in enumerate((ME, ME, ME, YOU, YOU))]
        self.assertEqual([reply.status_code for reply in codes], [202, 202, 429, 202, 503])
        self.assertTrue(all("Retry-After" in codes[n].headers for n in (2, 4)))
        again = client.post("/evidence/v2/jobs", json={"text": "Claim 0"}, headers=ME)  # full, but this one is running already
        self.assertEqual((again.status_code, again.json()["id"]), (202, codes[0].json()["id"]))

    def test_failures_are_explained_and_have_no_result(self):
        errors = iter([HTTPException(503, "Gemini is rate limited. No claim was checked."), ValueError("secret detail")])

        def fail(request, progress):
            raise next(errors)

        self.investigate = fail
        client = self.client(self.runner())
        for text in ("Gemini is rate limited. No claim was checked.", "The investigation failed because of an internal error."):
            job = self.ended(client, client.post("/evidence/v2/jobs", json={"text": CLAIM}, headers=ME).json()["id"])
            self.assertEqual((job["status"], job["error"], job["result_id"]), ("FAILED", text, None))
        self.assertEqual(self.cases.list("x"), [])
        self.assertNotIn("secret detail", self.printed.getvalue())
        self.assertEqual(len(self.runs), 2, "a failed investigation is not repeated by itself")

    def test_the_real_investigation_reports_its_steps(self):
        stages, ingestor = [], FakeIngestor({"https://one.example/a": (WON, "2026-03-09")})
        ingestor.store = rag_router.EvidenceStore()
        providers = {"search_news": lambda query, limit: found(hit("one")), "generate_json": FakeGemini("SUPPORTED", [(WON, "supports")]), "predict": None}
        with patch.dict(rag_router._providers, providers):
            made = rag_router._run_investigation(
                InvestigationRequest(text=CLAIM), rag_router.get_investigator(ingestor, rag_router.HybridRetriever(ingestor.store)),
                ingestor, stages.append,
            )
        self.assertEqual(made.report.verdict.value, "SUPPORTED")
        self.assertEqual([stage.value for stage in stages], ["FINDING_CLAIMS", "SEARCHING", "READING_ARTICLES", "ASSESSING"])


class WorkerTests(JobCase):
    request = InvestigationRequest(text=CLAIM)

    def test_work_left_by_a_stopped_server_is_continued(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "cases.db"
            old = JobStore(CaseStore(path), JobLimits(lease_seconds=0.1))
            job = old.submit("me", self.request)
            self.assertIsNotNone(old.claim("a server that is gone"))
            cases = CaseStore(path)
            runner = self.runner(cases, JobLimits(lease_seconds=0.1))
            runner.start()
            ended = wait_until(lambda: (now := runner.jobs.get("me", job.id)).status.value == "DONE" and now)
            self.assertIsNotNone(cases.investigation("me", ended.result_id))
            self.assertEqual(self.runs, [CLAIM])
            runner.stop()

    def test_a_long_investigation_keeps_its_claim(self):
        self.investigate = lambda request, progress: time.sleep(0.5) or case()
        runner = self.runner(limits=JobLimits(lease_seconds=0.1), workers=3)
        self.slots = threading.BoundedSemaphore(3)
        job = runner.submit("me", self.request)
        wait_until(lambda: runner.jobs.get("me", job.id).status.value == "DONE")
        self.assertEqual((self.runs, len(self.cases.list("me"))), ([CLAIM], 1))

    def test_a_deleted_workspace_stops_the_work_and_gets_no_result(self):
        reached = []

        def investigate(request, progress):
            self.cases.delete_all("me")
            progress(JobStage.ASSESSING)
            reached.append(1)  # the Gemini request would come here
            return case()

        self.investigate = investigate
        runner = self.runner()
        runner.jobs.submit("me", self.request)
        self.assertTrue(runner.run_next())
        self.investigate = lambda request, progress: self.cases.delete_all("me") or case()
        runner.jobs.submit("me", self.request)
        self.assertTrue(runner.run_next())
        self.assertEqual((reached, self.cases.list("me")), ([], []))

    def test_only_free_places_are_used(self):
        self.slots = threading.BoundedSemaphore(1)
        running, most = [], []

        def investigate(request, progress):
            running.append(1)
            most.append(len(running))
            time.sleep(0.02)
            running.pop()
            return case()

        self.investigate = investigate
        runner = self.runner()
        jobs = [runner.submit("me", InvestigationRequest(text=f"Claim {n}")) for n in range(3)]
        wait_until(lambda: all(runner.jobs.get("me", job.id).status.value == "DONE" for job in jobs))
        self.assertEqual(most, [1, 1, 1])

    def test_a_database_outage_does_not_end_the_worker(self):
        runner = self.runner()
        claim, calls = runner.jobs.claim, []

        def broken(worker):
            calls.append(1)
            if len(calls) < 3:
                raise DatabaseUnavailable("x")
            return claim(worker)

        runner.jobs.claim = broken
        job = runner.submit("me", self.request)
        wait_until(lambda: runner.jobs.get("me", job.id).status.value == "DONE")

    def test_an_idle_worker_leaves_the_database_alone(self):
        runner, calls = self.runner(), []
        claim = runner.jobs.claim
        runner.jobs.claim = lambda worker: calls.append(1) or claim(worker)
        runner.start()
        time.sleep(0.3)
        self.assertEqual(len(calls), 2)  # one look for each of the two threads


class Killed(BaseException):
    """The process ends here: no code of the job runs any more, and nothing is reported."""


class GeminiQuotaTests(JobCase):
    """A server that stops in the middle of an investigation must not send a Gemini request twice."""

    def setUp(self):
        super().setUp()
        self.now = [1000.0]
        self.cases = CaseStore(clock=lambda: self.now[0])
        self.gemini, self.die, self.news = FakeGemini("SUPPORTED", [(WON, "supports")]), None, "one"
        ingestor = FakeIngestor({f"https://{name}.example/a": (WON, "2026-03-09") for name in ("one", "two")})
        ingestor.store = rag_router.EvidenceStore()

        def stop(moment):
            if self.die == moment:
                self.die = None
                raise Killed

        def generate(prompt):
            step = len(self.gemini.prompts) + 1
            stop(f"before {step}")
            answer = self.gemini(prompt)  # counted: Google has the request
            stop(f"during {step}")
            return answer

        def search(query, limit):
            stop("search")
            return found(hit(self.news))

        def predict(text):
            stop("after 2")
            raise ValueError

        for change in (
            patch.dict(rag_router._providers, {"search_news": search, "generate_json": generate, "predict": predict}),
            patch.object(rag_router, "get_ingestor", lambda: ingestor), patch.object(rag_router, "get_cases", lambda: self.cases),
            patch.object(rag_router, "get_retriever", lambda: rag_router.HybridRetriever(ingestor.store)),
        ):
            change.start()
            self.addCleanup(change.stop)
        self.runner = rag_router.get_runner.__wrapped__()
        self.job = self.runner.jobs.submit("me", InvestigationRequest(text=CLAIM))

    def crash(self, moment):
        self.die = moment
        with self.assertRaises(Killed):
            self.runner.run_next()
        self.assertEqual(self.state().status.value, "RUNNING")
        self.now[0] += 61
        self.runner = rag_router.get_runner.__wrapped__()  # the next server

    def state(self):
        return self.runner.jobs.get("me", self.job.id)

    def rows(self):
        with self.cases.database.transaction() as run:
            return run("SELECT count(*) FROM job_requests").fetchone()[0]

    def finishes(self, requests):
        self.assertTrue(self.runner.run_next())
        self.assertEqual((self.state().status.value, len(self.gemini.prompts)), ("DONE", requests))
        result = self.cases.investigation("me", self.state().result_id)
        self.assertEqual(result.report.verdict.value, "SUPPORTED")
        self.assertEqual((self.rows(), len(self.cases.list("me"))), (0, 1), "the saved answers are deleted with the submission")

    def is_not_repeated(self, requests):
        self.assertTrue(self.runner.run_next())
        self.assertEqual((self.state().status.value, self.state().error), ("FAILED", NOT_REPEATED))
        self.assertFalse(self.runner.run_next())
        self.assertEqual((len(self.gemini.prompts), self.rows(), self.cases.list("me")), (requests, 0, []))

    def test_without_a_crash(self):
        self.finishes(2)

    def test_stopped_before_or_between_the_requests(self):
        self.crash("search")  # the claims have been found, their answer is saved
        self.assertEqual(len(self.gemini.prompts), 1)
        self.finishes(2)

    def test_stopped_after_the_last_answer(self):
        self.crash("after 2")
        self.assertEqual(len(self.gemini.prompts), 2)
        self.finishes(2)

    def test_stopped_while_gemini_was_asked(self):
        for step in (1, 2):
            with self.subTest(step=step):
                self.crash(f"during {step}")
                self.is_not_repeated(step)
            self.gemini.prompts.clear()
            self.job = self.runner.jobs.submit("me", InvestigationRequest(text=CLAIM))  # the visitor starts it again

    def test_a_request_that_may_have_been_sent_counts_as_sent(self):
        self.crash("before 1")
        self.is_not_repeated(0)

    def test_other_news_after_the_last_answer_is_not_a_reason_to_ask_again(self):
        self.crash("after 2")
        self.news = "two"
        self.is_not_repeated(2)

    def test_a_worker_that_lost_its_job_sends_nothing(self):
        jobs = self.runner.jobs
        jobs.claim("slow")
        self.now[0] += 61
        jobs.claim("next")
        for call in (lambda: jobs.begin_request(self.job.id, "slow", 1, "p"), lambda: jobs.save_answer(self.job.id, "slow", 1, {})):
            with self.assertRaises(JobLost):
                call()
        self.assertEqual(self.rows(), 0)
        self.assertIsNone(jobs.begin_request(self.job.id, "next", 1, "p"))

    def test_an_answer_that_cannot_be_saved_is_still_used(self):
        def broken(*values):
            raise DatabaseUnavailable("x")

        self.runner.jobs.save_answer = broken
        self.finishes(2)

    def test_a_deleted_workspace_leaves_no_answers(self):
        self.crash("search")
        self.assertEqual(self.rows(), 1)
        self.cases.delete_all("me")
        self.assertEqual(self.rows(), 0)


class SingleProcessTests(unittest.TestCase):
    def test_requested_processes(self):
        for arguments, environment, count in (
            ([], {}, 1), (["uvicorn", "app.main:app"], {}, 1), (["--workers", "4"], {}, 4), (["--workers=2"], {}, 2), (["-w3"], {}, 3),
            (["-w", "2"], {}, 2), ([], {"WEB_CONCURRENCY": "3"}, 3), (["--workers", "1"], {"WEB_CONCURRENCY": "3"}, 1),
            ([], {"WEB_CONCURRENCY": "auto"}, 1), (["--workers"], {}, 1),
        ):
            with self.subTest(arguments=arguments, environment=environment):
                self.assertEqual(limits.requested_processes(arguments, environment), count)

    def test_the_server_refuses_several_processes_only_with_phase_2(self):
        for flag, code in (("true", 1), ("", 0)):
            done = subprocess.run(
                [sys.executable, "-c", "import app.main"], cwd=BACKEND_DIR, capture_output=True, text=True, timeout=90,
                env=os.environ | {"WEB_CONCURRENCY": "2", "FACTSHIELD_RAG_ENABLED": flag},
            )
            self.assertEqual(done.returncode, code, done.stderr[-500:])
            self.assertIn("--workers 1", done.stderr + done.stdout)


if __name__ == "__main__":
    unittest.main()
