"""Where user data is kept: the same rules for local files and for PostgreSQL.

The PostgreSQL tests need a server for tests, and are skipped without it:
    FACTSHIELD_TEST_DATABASE_URL=postgresql://... python -m unittest tests/test_storage.py
Each test makes its own new database there and deletes only that one.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import history, import_data, main
from app.accounts import MAX_SESSIONS, AccountStore, NameTaken
from app.database import MIGRATIONS, DatabaseUnavailable, IntegrityError, PostgresDatabase, database_url
from app.history import DatabaseHistory
from app.limits import limiter
from app.rag.cases import CaseStore, ConversationFull, new_id
from app.rag.config import CaseLimits, JobLimits
from app.rag.jobs import INTERRUPTED, JobStore, RequestNotRepeated
from app.rag.models import Comparison, Exchange, InvestigationRequest, JobStage
from tests.test_interactive import case

SERVER = os.getenv("FACTSHIELD_TEST_DATABASE_URL", "")


def exchange(question="Q?"):
    return Exchange(id="m", asked_at="now", question=question, status="ANSWERED")


def comparison():
    side = case().report.sources[0]
    return Comparison(id=new_id("cmp"), created_at="2026-12-26T00:00:00+00:00", title="A and B", status="COMPARED", explanation="", a=side, b=side)


class StoreRules:
    """Run by both classes below. `database()` opens the same storage again, like a restarted server."""

    def test_records_survive_a_restart_and_stay_private(self):
        item, other = case(), case()
        item.title = "இந்தியா\0 won 100% ?"
        cases = CaseStore(self.database("cases.db"))
        cases.save("me", item)
        cases.save("you", other)
        for number in range(3):
            self.assertTrue(cases.add_exchange("me", item.id, exchange(f"Q{number}")))
        token = cases.share("me", item.id).token
        cases = CaseStore(self.database("cases.db"))
        saved = cases.investigation("me", item.id)
        self.assertEqual((saved.report, saved.timeline), (item.report, item.timeline))
        self.assertIn("won 100% ?", cases.list("me")[0].title)
        self.assertEqual([entry.question for entry in cases.exchanges("me", item.id)], ["Q0", "Q1", "Q2"])
        self.assertEqual(cases.shared(token).id, item.id)
        self.assertIsNone(cases.investigation("you", item.id))
        self.assertEqual(cases.exchanges("you", item.id), [])
        self.assertFalse(cases.add_exchange("you", item.id, exchange()))
        self.assertIsNone(cases.share("you", item.id))
        self.assertFalse(cases.delete("you", item.id))
        cases.unshare("you", item.id)
        self.assertIsNotNone(cases.shared(token))
        self.assertTrue(cases.delete("me", item.id))
        self.assertIsNone(cases.shared(token))
        self.assertEqual([entry.id for entry in cases.list("you")], [other.id])

    def test_limits_and_links(self):
        now = [1000.0]
        cases = CaseStore(
            self.database("cases.db"), CaseLimits(keep_seconds=100, max_per_owner=2, max_questions=1, share_seconds=10), lambda: now[0],
        )
        items = [case() for _ in range(3)]
        for item in items:
            now[0] += 1
            cases.save("me", item)
        self.assertEqual([entry.id for entry in cases.list("me")], [items[2].id, items[1].id])
        self.assertEqual([entry.id for entry in cases.list("me", 1, 1)], [items[1].id])
        cases.add_exchange("me", items[2].id, exchange())
        with self.assertRaises(ConversationFull):
            cases.add_exchange("me", items[2].id, exchange())
        first, second = (cases.share("me", items[2].id).token for _ in range(2))
        self.assertEqual((cases.shared(first), cases.shared(second).id), (None, items[2].id))
        self.assertTrue(cases.list("me")[0].shared)
        now[0] += 11
        self.assertIsNone(cases.shared(second))
        now[0] += 200
        cases.save("you", case())
        self.assertEqual(cases.list("me"), [])

    def test_accounts(self):
        now = [1_800_000_000.0]
        accounts = AccountStore(self.database("accounts.db"), clock=lambda: now[0])
        number = accounts.create("Kavi", "river stone 42", "owner-1")
        for name, owner in (("kavi", "owner-2"), ("Other", "owner-1")):
            with self.assertRaises(NameTaken):
                accounts.create(name, "river stone 42", owner)
        second = accounts.create("Other", "river stone 42", "owner-2")
        tokens = [accounts.start_session(number)[0] for _ in range(MAX_SESSIONS + 2)]
        accounts = AccountStore(self.database("accounts.db"), clock=lambda: now[0])
        self.assertEqual((accounts.check("KAVI", "river stone 42"), accounts.check("Kavi", "wrong")), (number, None))
        self.assertEqual(accounts.session(tokens[-1]), (number, "Kavi", "owner-1"))
        self.assertEqual(sum(accounts.session(token) is not None for token in tokens), MAX_SESSIONS)
        self.assertTrue(accounts.owns("owner-1"))
        accounts.change_password(number, "another stone 7")
        self.assertIsNone(accounts.session(tokens[-1]))
        self.assertEqual(accounts.check("Kavi", "another stone 7"), number)
        token, _ = accounts.start_session(number)
        accounts.delete(number)
        self.assertIsNone(accounts.session(token))
        self.assertEqual([entry["id"] for entry in accounts.list()], [second])

    def test_a_comparison_link_opens_only_that_comparison(self):
        now = [1000.0]
        cases = CaseStore(self.database("cases.db"), CaseLimits(share_seconds=10), lambda: now[0])
        item, investigation = comparison(), case()
        cases.save("me", item)
        cases.save("me", investigation)
        self.assertIsNone(cases.share("you", item.id, "comparison"))
        self.assertIsNone(cases.share("me", item.id), "each endpoint shares only its own kind")
        self.assertIsNone(cases.share("me", investigation.id, "comparison"))
        first, token = (cases.share("me", item.id, "comparison").token for _ in range(2))
        other = cases.share("me", investigation.id).token
        self.assertGreaterEqual(len(token), 43)
        self.assertIsNone(cases.shared_comparison(first))
        self.assertEqual(cases.shared_comparison(token), item)
        self.assertEqual((cases.shared(token), cases.shared_comparison(other)), (None, None))
        with cases.database.transaction() as run:
            self.assertNotIn(token, str(run("SELECT * FROM shares").fetchall()))
        cases.unshare("you", item.id)
        self.assertIsNotNone(cases.shared_comparison(token))
        cases.unshare("me", item.id)
        self.assertIsNone(cases.shared_comparison(token))
        self.assertIsNotNone(cases.shared(other), "the other link still works")
        token = cases.share("me", item.id, "comparison").token
        now[0] += 11
        self.assertIsNone(cases.shared_comparison(token))
        token = cases.share("me", item.id, "comparison").token
        cases.delete("me", item.id)
        self.assertIsNone(cases.shared_comparison(token))

    def test_the_queue_of_jobs(self):
        now, request = [1000.0], InvestigationRequest(text="இந்தியா won?")
        cases = CaseStore(self.database("cases.db"), clock=lambda: now[0])
        jobs = JobStore(cases, JobLimits(lease_seconds=10, keep_seconds=100))
        first = jobs.submit("me", request)
        self.assertEqual(jobs.submit("me", request).id, first.id)
        now[0] += 1
        other = jobs.submit("you", request)
        self.assertNotEqual(other.id, first.id)
        self.assertIsNone(jobs.get("you", first.id))
        # After a restart, another server claims the oldest one, and nobody else gets the same job.
        again = JobStore(CaseStore(self.database("cases.db"), clock=lambda: now[0]), jobs.limits)
        self.assertEqual(again.claim("w1"), (first.id, "me", request))
        self.assertEqual(jobs.claim("w2")[0], other.id)
        self.assertIsNone(jobs.claim("w3"))
        self.assertTrue(again.renew(first.id, "w1", JobStage.SEARCHING))
        self.assertEqual((jobs.get("me", first.id).status.value, jobs.get("me", first.id).stage.value), ("RUNNING", "SEARCHING"))
        # w1 goes on reporting and keeps its job. w2 stops, so its job is taken over.
        now[0] += 9
        self.assertTrue(again.renew(first.id, "w1"))
        now[0] += 2
        self.assertEqual(jobs.claim("w3")[0], other.id)
        item = case()
        self.assertFalse(jobs.finish(other.id, "w2", "you", item), "a worker that lost its claim saves nothing")
        self.assertFalse(jobs.renew(other.id, "w2"))
        self.assertFalse(jobs.fail(other.id, "w2", "x"))
        self.assertEqual(cases.list("you"), [])
        self.assertTrue(again.finish(first.id, "w1", "me", item))
        self.assertFalse(again.finish(first.id, "w1", "me", case()))
        self.assertEqual((jobs.get("me", first.id).result_id, [entry.id for entry in cases.list("me")]), (item.id, [item.id]))
        # Interrupted for the second time: reported, not repeated.
        now[0] += 11
        self.assertIsNone(jobs.claim("w4"))
        self.assertEqual((jobs.get("you", other.id).status.value, jobs.get("you", other.id).error), ("FAILED", INTERRUPTED))
        self.assertFalse(jobs.unfinished())
        with cases.database.transaction() as run:
            self.assertEqual({row[0] for row in run("SELECT request FROM jobs").fetchall()}, {""}, "the text is not kept")
        self.assertNotEqual(jobs.submit("me", request).id, first.id)
        cases.delete_all("me")
        self.assertIsNone(jobs.claim("w5"))
        now[0] += 200
        jobs.submit("x", request)
        self.assertIsNone(jobs.get("you", other.id))

    def test_gemini_requests_are_recorded_with_their_job(self):
        now, answer = [1000.0], {"claims": [{"text": "இந்தியா \0 won", "n": None}]}
        jobs = JobStore(CaseStore(self.database("cases.db"), clock=lambda: now[0]), JobLimits(lease_seconds=10))
        job = jobs.submit("me", InvestigationRequest(text="x"))
        jobs.claim("w1")
        self.assertIsNone(jobs.begin_request(job.id, "w1", 1, "first"))
        jobs.save_answer(job.id, "w1", 1, answer)
        self.assertIsNone(jobs.begin_request(job.id, "w1", 2, "second"))
        now[0] += 11
        jobs = JobStore(CaseStore(self.database("cases.db"), clock=lambda: now[0]), jobs.limits)
        jobs.claim("w2")
        self.assertEqual(json.loads(jobs.begin_request(job.id, "w2", 1, "first")), answer)
        for number, prompt in ((1, "another"), (2, "second")):
            with self.assertRaises(RequestNotRepeated):
                jobs.begin_request(job.id, "w2", number, prompt)
        # Interrupted for the second time: the answers go too.
        now[0] += 11
        self.assertIsNone(jobs.claim("w3"))
        with jobs._db.transaction() as run:
            self.assertEqual(run("SELECT count(*) FROM job_requests").fetchone()[0], 0)
        # Deleting the workspace deletes its jobs, and the database deletes what belongs to them.
        job = jobs.submit("me", InvestigationRequest(text="y"))
        jobs.claim("w4")
        jobs.begin_request(job.id, "w4", 1, "first")
        jobs._cases.delete_all("me")
        with jobs._db.transaction() as run:
            self.assertEqual(run("SELECT count(*) FROM job_requests").fetchone()[0], 0)

    def test_a_result_that_cannot_be_saved_does_not_end_the_job(self):
        jobs = JobStore(CaseStore(self.database("cases.db")))
        job, item = jobs.submit("me", InvestigationRequest(text="x")), case()
        jobs._cases.save("me", item)
        jobs.claim("w")
        with self.assertRaises(IntegrityError):
            jobs.finish(job.id, "w", "me", item)  # the id exists already
        self.assertEqual(jobs.get("me", job.id).status.value, "RUNNING")

    def test_a_recovery_link_is_used_once(self):
        store = AccountStore(self.database("accounts.db"))
        number = store.create("Kavi", "river stone 42", "owner")
        self.assertTrue(store.confirm_email(store.start_link(number, "confirm", "kavi@example.org")))
        self.assertEqual(store.recovery_address("KAVI"), (number, "Kavi", "kavi@example.org"))
        session, _ = store.start_session(number)
        token, done, together = store.start_link(number, "reset", "kavi@example.org"), [], threading.Barrier(4)

        def use(password):
            together.wait(20)
            done.append((store.reset_password(token, password), password))

        threads = [threading.Thread(target=use, args=(f"new password {index}",)) for index in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        worked = [password for result, password in done if result == ("Kavi", "kavi@example.org")]
        self.assertEqual((len(done), len(worked)), (4, 1))
        self.assertEqual((store.check("Kavi", worked[0]), store.check("Kavi", "river stone 42"), store.session(session)), (number, None, None))
        store.delete(number)
        self.assertIsNone(store.email(number))

    def test_a_failed_change_leaves_nothing_behind(self):
        database = self.database("cases.db")
        CaseStore(database).save("me", case())
        with self.assertRaises(ZeroDivisionError), database.transaction() as run:
            run("DELETE FROM cases")
            with database.transaction() as inner:
                inner("DELETE FROM cases")
            1 / 0
        self.assertEqual(len(CaseStore(database).list("me")), 1)


class LocalStoreTests(StoreRules, unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def database(self, name):
        from app import accounts
        from app.database import SqliteDatabase
        from app.rag import cases
        return SqliteDatabase(self.folder / name, {"cases.db": cases._SCHEMA, "accounts.db": accounts._SCHEMA}[name])


@unittest.skipUnless(SERVER and importlib.util.find_spec("psycopg"), "needs FACTSHIELD_TEST_DATABASE_URL and requirements-postgres.txt")
class PostgresStoreTests(StoreRules, unittest.TestCase):
    def setUp(self):
        import psycopg
        self.psycopg = psycopg
        self.name = name = f"factshield_test_{secrets.token_hex(6)}"
        self.admin(f"CREATE DATABASE {name}")
        self.addCleanup(self.admin, f"DROP DATABASE {name} WITH (FORCE)")
        base, _, query = SERVER.partition("?")
        self.url = f"{base.rsplit('/', 1)[0]}/{name}" + (f"?{query}" if query else "")
        self.opened = []
        self.addCleanup(lambda: [item.close() for item in self.opened])

    def admin(self, sql):
        with self.psycopg.connect(SERVER, autocommit=True) as connection:
            connection.execute(sql)

    def database(self, name=None):
        self.opened.append(PostgresDatabase(self.url))
        return self.opened[-1]

    def test_servers_that_start_together_migrate_once(self):
        errors = []

        def start():
            try:
                self.database()
            except Exception as error:
                errors.append(error)

        threads = [threading.Thread(target=start) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(errors, [])
        with self.database().transaction() as run:
            self.assertEqual(run("SELECT count(*), max(version) FROM schema_version").fetchone(), (len(MIGRATIONS), len(MIGRATIONS)))

    def test_servers_that_look_together_never_share_a_job(self):
        stores = [JobStore(CaseStore(self.database()), JobLimits(per_owner=99, everyone=99)) for _ in range(4)]
        ids = {stores[0].submit("me", InvestigationRequest(text=f"claim {n}")).id for n in range(20)}
        taken, together = [], threading.Barrier(4)

        def work(store, name):
            together.wait(20)
            while store.unfinished():
                found = store.claim(name)
                if found:
                    taken.append(found[0])
                    store.fail(found[0], name, "x")

        threads = [threading.Thread(target=work, args=(store, f"w{n}")) for n, store in enumerate(stores)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual((len(taken), set(taken)), (20, ids))

    def test_the_same_request_at_two_servers_is_one_job(self):
        stores = [JobStore(CaseStore(self.database())) for _ in range(4)]
        for number in range(8):
            made, together = [], threading.Barrier(4)

            def submit(store):
                together.wait(20)
                made.append(store.submit("me", InvestigationRequest(text=f"claim {number}")).id)

            threads = [threading.Thread(target=submit, args=(store,)) for store in stores]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(20)
            self.assertEqual((len(made), len(set(made))), (4, 1))
            stores[0]._cases.delete_all("me")

    def test_a_database_of_an_older_version_is_upgraded(self):
        for version in range(1, len(MIGRATIONS)):
            with self.subTest(version=version):
                self.setUp()
                with patch("app.database.MIGRATIONS", MIGRATIONS[:version]):
                    cases, item = CaseStore(self.database()), case()
                    cases.save("me", item)
                cases = CaseStore(self.database())
                self.assertEqual(cases.investigation("me", item.id), item)
                jobs = JobStore(cases)
                job = jobs.submit("me", InvestigationRequest(text="x"))
                jobs.claim("w")
                self.assertIsNone(jobs.begin_request(job.id, "w", 1, "p"))

    def test_showing_what_would_be_copied_changes_nothing(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(import_data, "HISTORY", Path(folder)), \
                patch.dict(os.environ, {"FACTSHIELD_RAG_DATA": folder, "DATABASE_URL": self.url}), \
                patch.object(import_data, "shared_database", self.database), contextlib.redirect_stdout(io.StringIO()) as shown:
            CaseStore(Path(folder) / "cases.db").save("me", case())
            self.assertEqual(import_data.main([]), 0)
            self.assertEqual(self.opened, [], "the database was not even opened")
            self.assertEqual(import_data.main(["--copy"]), 0)
            self.assertEqual(import_data.main(["--copy"]), 1)
        self.assertIn("cases: 1", shown.getvalue())
        self.assertIn("Nothing was copied.", shown.getvalue())
        self.assertEqual(len(CaseStore(self.database()).list("me")), 1)

    def test_a_lost_connection_is_opened_again(self):
        database = self.database()
        cases = CaseStore(database)
        cases.save("me", case())
        cut = f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{self.name}'"
        self.admin(cut)
        with self.assertRaises(DatabaseUnavailable):
            cases.list("me")
        self.assertEqual(len(cases.list("me")), 1)
        # After a pause the connection is tested first, so not even one request fails.
        self.admin(cut)
        database._used -= database.CHECK_AFTER + 1
        self.assertEqual(len(cases.list("me")), 1)

    def test_history(self):
        store = DatabaseHistory(self.database())
        added, databases, together = [], [self.database() for _ in range(5)], threading.Barrier(5)

        def add(database):
            together.wait(20)
            added.append(DatabaseHistory(database).add("predictions", {"news_text": "இ", "owner": "me"}))

        # Every new record waits a moment between choosing its number and saving, so an overlap is certain.
        with store._database.transaction() as run:
            run("CREATE FUNCTION wait() RETURNS trigger AS 'BEGIN PERFORM pg_sleep(0.1); RETURN NEW; END' LANGUAGE plpgsql")
            run("CREATE TRIGGER wait BEFORE INSERT ON history FOR EACH ROW EXECUTE FUNCTION wait()")
        threads = [threading.Thread(target=add, args=(database,)) for database in databases]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(sorted(item["id"] for item in added), [1, 2, 3, 4, 5])
        store.remove("predictions", [2, 3])
        store.save_all("activity", [{"action": "a"}, {"action": "b"}])
        store.save_all("activity", [{"action": "b"}])
        again = DatabaseHistory(self.database())
        self.assertEqual([item["id"] for item in again.load("predictions")], [1, 4, 5])
        self.assertEqual(again.load("predictions")[0]["news_text"], "இ")
        self.assertEqual(again.load("activity"), [{"action": "b"}])

    def test_local_data_can_be_moved(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            folder = Path(folder)
            cases, accounts, item = CaseStore(folder / "cases.db"), AccountStore(folder / "accounts.db"), case()
            cases.save("owner-1", item)
            cases.add_exchange("owner-1", item.id, exchange())
            link = cases.share("owner-1", item.id).token
            number = accounts.create("Kavi", "river stone 42", "owner-1")
            token, _ = accounts.start_session(number)
            accounts.confirm_email(accounts.start_link(number, "confirm", "kavi@example.org"))
            (folder / "predictions.json").write_text(json.dumps([{"id": 7, "news_text": "old"}, {"id": 9, "owner": "owner-1"}]))
            before = {path.name: path.read_bytes() for path in folder.iterdir()}
            found = import_data.read_local(folder, folder)
            database = self.database()
            import_data.copy(found, database)
            self.assertEqual(AccountStore(database).recovery_address("kavi")[1:], ("Kavi", "kavi@example.org"))
            self.assertEqual({path.name: path.read_bytes() for path in folder.iterdir()}, before)
        cases, accounts = CaseStore(database), AccountStore(database)
        self.assertEqual(cases.investigation("owner-1", item.id), item)
        self.assertEqual((len(cases.exchanges("owner-1", item.id)), cases.shared(link).id), (1, item.id))
        self.assertEqual(accounts.session(token), (number, "Kavi", "owner-1"))
        self.assertEqual(accounts.check("kavi", "river stone 42"), number)
        self.assertEqual([entry["id"] for entry in DatabaseHistory(database).load("predictions")], [7, 9])
        # New rows continue after the copied ones, and a second copy is refused.
        self.assertGreater(accounts.create("Next", "river stone 42", "owner-2"), number)
        self.assertTrue(cases.add_exchange("owner-1", item.id, exchange()))
        with self.assertRaises(ValueError):
            import_data.copy(found, database)

    script = """
import json, sys
from unittest.mock import patch
from app import history
def no_files(*a): raise AssertionError("a local file was used")
history.load_json_list = history.save_json_list = no_files
from fastapi.testclient import TestClient
import app.main as main
client = TestClient(main.app, headers={"X-Workspace-Key": "k" * 40}, base_url="http://localhost")
from app.rag import router
class NoInternet:
    def investigate(self, claim): return router.InvestigationReport(explanation="", verdict="UNVERIFIED", claims=[], sources=[], checked_at="2026-12-27")
router.get_investigator = lambda *parts: NoInternet()
if sys.argv[1] == "write":
    client.post("/predict", json={"news_text": "mine"}); client.post("/predict", json={"news_text": "gone"}); assert client.post("/verify", json={"claim": "The bridge opened."}).status_code == 200
    client.delete("/history/2")
    signed_in = client.post("/auth/register", json={"username": "Kavi", "password": "river stone 42"})
    assert client.get("/history").status_code == 401, "the key of an account must not work on its own"
else:
    signed_in = client.post("/auth/login", json={"username": "kavi", "password": "river stone 42"})
assert signed_in.status_code < 300 and "token" not in signed_in.json()
client.headers["X-Workspace-Key"] = "session"
health = client.get("/health")
print(json.dumps([health.status_code, health.json()["storage"], [x["news_text"] for x in client.get("/history").json()["items"]],
    len(client.get("/verify/history").json()["items"]), len(main.activity_db)]))
"""

    def test_the_whole_server_keeps_its_data(self):
        with tempfile.TemporaryDirectory() as folder:
            for step in ("write", "read"):
                done = subprocess.run(
                    [sys.executable, "-c", self.script, step], cwd=BACKEND_DIR, capture_output=True, text=True, timeout=90,
                    env=os.environ | {"DATABASE_URL": self.url, "FACTSHIELD_RAG_ENABLED": "true", "FACTSHIELD_RAG_DATA": folder},
                )
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(done.stdout.strip().splitlines()[-1]), [200, "postgresql", ["mine"], 1, 4])
            self.assertEqual([path.name for path in Path(folder).iterdir() if path.name in ("cases.db", "accounts.db")], [])


class OldLocalFileTests(unittest.TestCase):
    def test_a_file_from_before_jobs_gets_the_new_table(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path, item = Path(folder) / "cases.db", case()
            CaseStore(path).save("me", item)
            old = sqlite3.connect(path)
            old.execute("DROP TABLE jobs")
            old.commit()
            old.close()
            cases = CaseStore(path)
            self.assertEqual(cases.investigation("me", item.id), item)
            self.assertEqual(JobStore(cases).submit("me", InvestigationRequest(text="x")).status.value, "QUEUED")


class ConfigurationTests(unittest.TestCase):
    def test_address(self):
        for value, result in (("", None), (" postgresql://x/y ", "postgresql://x/y"), ("postgres://x/y", "postgres://x/y")):
            with patch.dict(os.environ, {"DATABASE_URL": value}):
                self.assertEqual(database_url(), result)
        with patch.dict(os.environ, {"DATABASE_URL": "mysql://user:secret@x/y"}), self.assertRaises(RuntimeError) as caught:
            database_url()
        self.assertNotIn("secret", str(caught.exception))

    def test_an_unreachable_database_is_a_service_error_without_details(self):
        try:
            import psycopg  # noqa: F401
        except ImportError:
            self.skipTest("psycopg is not installed")
        with self.assertRaises(DatabaseUnavailable) as caught:
            PostgresDatabase("postgresql://user:secret@127.0.0.1:1/x")
        self.assertNotIn("secret", str(caught.exception))

    def test_the_server_answers_503(self):
        class Broken:
            def transaction(self):
                raise DatabaseUnavailable("OperationalError")

        limiter.reset()
        broken = DatabaseHistory(Broken())
        with (
            patch.object(main, "history_database", broken), patch.object(main, "shared_database", lambda: Broken()),
            patch.object(main, "predictions_db", []), patch.object(main, "activity_db", []), contextlib.redirect_stdout(io.StringIO()),
        ):
            client = TestClient(main.app)
            for reply in (client.get("/health"), client.post("/predict", json={"news_text": "x"})):
                self.assertEqual((reply.status_code, reply.headers["Retry-After"]), (503, "60"))
                self.assertNotIn("Operational", reply.text)
            self.assertEqual(main.predictions_db, [], "a record that was not saved must not appear")


class HistoryFileTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.addCleanup(limiter.reset)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "predictions.json"
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def test_a_crash_while_saving_keeps_the_old_file(self):
        history.save_json_list(self.path, [{"id": 1}])

        def crash(data, file, **options):
            file.write('[{"id": 1}, {"i')
            raise OSError("disk full")

        with patch.object(history.json, "dump", crash):
            history.save_json_list(self.path, [{"id": 1}, {"id": 2}])
        self.assertEqual(history.load_json_list(self.path), [{"id": 1}])
        self.assertEqual([path.name for path in self.path.parent.iterdir()], ["predictions.json"])

    def test_a_damaged_file_is_kept(self):
        for text in ('[{"id": 1}, {"i', '{"not": "a list"}'):
            self.path.write_text(text)
            self.assertEqual(history.load_json_list(self.path), [])
            history.save_json_list(self.path, [{"id": 5}])
            self.assertIn(text, [path.read_text() for path in self.path.parent.glob("*.damaged-*.json")])

    def test_records_added_together_get_their_own_ids(self):
        records, next_id = [], main.get_next_id

        def slow(items):
            number = next_id(items)
            time.sleep(0.002)  # so that an overlap is certain
            return number

        with patch.object(main, "history_database", None), patch.object(main, "get_next_id", slow):
            threads = [
                threading.Thread(target=lambda: [main.add_record(records, self.path, {"news_text": "x"}, "me") for _ in range(10)])
                for _ in range(8)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(sorted(item["id"] for item in records), list(range(1, 81)))
        self.assertEqual(json.loads(self.path.read_text()), records)

    def test_old_endpoints_have_limits_and_accept_odd_input(self):
        with (
            patch.object(main, "history_database", None), patch.object(main, "save_json_list"), patch.object(main, "predictions_db", []),
            patch.object(main, "verifications_db", []), patch.object(main, "activity_db", []),
        ):
            client = TestClient(main.app)
            for _ in range(60):
                self.assertEqual(client.post("/verify", json={"claim": None}).status_code, 422)
            self.assertEqual(client.post("/verify", json={"claim": "x"}).status_code, 429)
            for path, field, count in (("/predict", "news_text", 120), ("/predict/url", "url", 60)):
                codes = {client.post(path, json={field: None}).status_code for _ in range(count)}
                self.assertEqual(codes, {200}, path)
                reply = client.post(path, json={field: "x"})
                self.assertEqual(reply.status_code, 429, path)
                self.assertIn("Retry-After", reply.headers)
            self.assertEqual(client.get("/health").json(), {"status": "ok", "storage": "local files"})


if __name__ == "__main__":
    unittest.main()
