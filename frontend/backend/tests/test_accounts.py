"""Accounts, sessions and what happens to a workspace's records. All stores are temporary."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import accounts, main, workspace
from app.accounts import AccountStore, NameTaken
from app.limits import limiter
from app.origins import Cors
from app.rag.cases import CaseStore
from tests.test_interactive import case

KEY = "k" * 43
GOOD = {"username": "Kavi", "password": "river stone 42"}


class AccountCase(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.addCleanup(limiter.reset)
        # The real cost makes every password check take a tenth of a second.
        real = accounts.hashlib.scrypt
        cheap = patch.object(accounts.hashlib, "scrypt", lambda *a, **k: real(*a, **(k | {"n": 2, "p": 1})))
        cheap.start()
        self.addCleanup(cheap.stop)
        self.now, self.deleted = [1_800_000_000.0], []
        self.store = AccountStore(clock=lambda: self.now[0])
        before = workspace._accounts
        self.addCleanup(lambda: workspace.use_accounts(before))
        hooks = list(accounts._delete_records)
        self.addCleanup(lambda: accounts._delete_records.__setitem__(slice(None), hooks))
        accounts.connect(self.deleted.append)
        workspace.use_accounts(lambda: self.store)
        app = FastAPI()
        app.include_router(accounts.router)
        app.dependency_overrides[accounts.get_accounts] = lambda: self.store

        @app.get("/owner")
        def owner(value: str = Depends(workspace.require_workspace)):
            return value

        self.client = TestClient(app, base_url="http://localhost")

    def headers(self, key):
        """What a browser sends: a key in the header, or its session in the cookie."""
        self.client.cookies.clear()
        if key and key.startswith("fs-session-"):
            return {"X-Workspace-Key": "session", "Cookie": f"factshield_session={key}"}
        return {"X-Workspace-Key": key} if key else {}

    def post(self, path, body=None, key=KEY, **headers):
        return self.client.post(f"/auth/{path}", json=body, headers=self.headers(key) | headers)

    def token(self, reply):
        """The session is only in the cookie, never in the reply."""
        token = reply.cookies["factshield_session"]
        self.assertNotIn(token, reply.text)
        self.assertNotIn("token", reply.json())
        return token

    def owner(self, key):
        reply = self.client.get("/owner", headers=self.headers(key))
        return reply.json() if reply.status_code == 200 else reply.status_code

    def register(self):
        reply = self.post("register", GOOD)
        self.assertEqual(reply.status_code, 201, reply.text)
        return self.token(reply)


class AccountTests(AccountCase):
    def test_an_account_keeps_the_work_and_opens_it_elsewhere(self):
        before = self.owner(KEY)
        first = self.register()
        reply = self.post("login", GOOD | {"username": "kavi"}, key=None)
        second = self.token(reply)
        self.assertEqual((self.owner(first), self.owner(second), reply.json()["username"]), (before, before, "Kavi"))
        self.assertNotEqual(first, second)

    def test_the_old_key_stops_working(self):
        self.register()
        self.assertEqual(self.owner(KEY), 401)
        self.assertEqual(self.post("register", GOOD | {"username": "other"}).status_code, 401)
        self.assertNotEqual(self.owner("z" * 43), 401)

    def test_wrong_name_and_wrong_password_look_the_same(self):
        self.register()
        wrong = self.post("login", GOOD | {"password": "wrong password"}, key=None)
        unknown = self.post("login", GOOD | {"username": "nobody"}, key=None)
        self.assertEqual((wrong.status_code, wrong.json()), (403, unknown.json()))

    def test_sign_out_and_expiry(self):
        first, second = self.register(), self.token(self.post("login", GOOD, key=None))
        self.assertEqual(self.post("logout", key=first).status_code, 204)
        self.assertEqual(self.owner(first), 401)
        self.assertIsInstance(self.owner(second), str)
        self.now[0] += accounts.SESSION_SECONDS
        self.assertEqual(self.owner(second), 401)
        self.assertEqual(self.owner("fs-session-" + "x" * 43), 401)

    def test_a_new_password_signs_out_everywhere(self):
        first = self.register()
        self.assertEqual(self.post("password", {"password": "wrong", "new_password": "another river 7"}, first).status_code, 403)
        self.assertEqual(self.post("password", {"password": GOOD["password"], "new_password": "short"}, first).status_code, 422)
        new = self.token(self.post("password", {"password": GOOD["password"], "new_password": "another river 7"}, first))
        self.assertEqual((self.owner(first), isinstance(self.owner(new), str)), (401, True))
        self.assertEqual(self.post("login", GOOD, key=None).status_code, 403)

    def test_deleting_needs_the_password_and_removes_the_records(self):
        token = self.register()
        owner = self.owner(token)
        self.assertEqual(self.post("delete", {"password": "wrong"}, token).status_code, 403)
        self.assertEqual(self.post("delete", {"password": GOOD["password"]}).status_code, 401)
        self.assertEqual((self.deleted, len(self.store.list())), ([], 1))
        self.assertEqual(self.post("delete", {"password": GOOD["password"]}, token).status_code, 204)
        self.assertEqual((self.deleted, self.store.list(), self.owner(token)), ([owner], [], 401))

    def test_rules_for_names_and_passwords(self):
        for change, status in (
            ({"username": "ab"}, 422), ({"username": "a b c"}, 422), ({"username": "me@example.com"}, 422),
            ({"password": "short"}, 422), ({"password": "aaaaaaaaaaaaaa"}, 422), ({"password": "kavi12345678"}, 422),
            ({"password": "x" * 129}, 422), ({"role": "admin"}, 422),
        ):
            self.assertEqual(self.post("register", GOOD | change).status_code, status, change)
        self.assertEqual(self.post("register", GOOD, key=None).status_code, 401)
        limiter.reset()
        self.register()
        self.assertEqual(self.post("register", GOOD | {"username": "KAVI"}, "m" * 43).status_code, 409)

    def test_a_password_never_appears_in_an_error(self):
        reply = self.post("register", {"username": "x" * 65, "password": "river stone 42"})
        self.assertEqual((reply.status_code, "river" in reply.text), (422, False))

    def test_guessing_is_limited_for_each_account(self):
        self.register()
        replies = [self.post("login", GOOD | {"password": f"guess number {n}"}, key=None).status_code for n in range(21)]
        self.assertEqual((replies[:20], replies[20]), ([403] * 20, 429))

    def test_only_hashes_are_stored(self):
        token = self.register()
        dump = "\n".join(self.store._db.connection.iterdump())
        for secret in (GOOD["password"], token, KEY):
            self.assertNotIn(secret, dump)

    def test_old_sessions_are_dropped(self):
        self.register()
        for _ in range(accounts.MAX_SESSIONS + 5):
            self.now[0] += 1
            self.store.start_session(1)
        self.assertEqual(self.store._one("SELECT COUNT(*) FROM sessions")[0], accounts.MAX_SESSIONS)

    def test_two_people_cannot_take_one_name_or_workspace(self):
        self.store.create("one", "p", "owner")
        for name, owner in (("ONE", "other"), ("two", "owner")):
            with self.assertRaises(NameTaken):
                self.store.create(name, "p", owner)


class CookieTests(AccountCase):
    """The cookie itself, and requests that another site starts."""

    def cookie(self, reply):
        name, _, rest = reply.headers["set-cookie"].partition("=")
        value, *attributes = [part.strip().lower() for part in rest.split(";")]
        return name, value, set(attributes)

    def test_the_flags(self):
        for base, production, name, secure in (
            ("http://localhost", "", "factshield_session", False), ("http://api.example.org", "", "__Host-factshield_session", True),
            ("https://api.example.org", "", "__Host-factshield_session", True), ("http://localhost", "true", "__Host-factshield_session", True),
        ):
            limiter.reset()
            self.store = AccountStore(clock=lambda: self.now[0])
            self.client.base_url = base
            with self.subTest(base, production=production), patch.dict(os.environ, {"FACTSHIELD_PRODUCTION": production}):
                found, value, attributes = self.cookie(self.post("register", GOOD))
                self.assertEqual(found, name)
                self.assertTrue(value.startswith("fs-session-"))
                self.assertEqual("secure" in attributes, secure)
                self.assertLessEqual({"httponly", "samesite=strict", "path=/", f"max-age={accounts.SESSION_SECONDS}"}, attributes)
                self.assertFalse(any(item.startswith("domain") for item in attributes))

    def test_a_cookie_alone_opens_nothing(self):
        token = self.register()
        cookie = {"Cookie": f"factshield_session={token}"}
        self.assertEqual(self.client.get("/owner", headers=cookie).status_code, 401)
        # Another key in the header is that workspace, whatever the cookie says.
        other = self.client.get("/owner", headers=cookie | {"X-Workspace-Key": "z" * 43}).json()
        self.assertNotEqual(other, self.owner(token))
        # The same for the routes of the account. A form on another site can send a cookie, but not the header.
        self.client.cookies.clear()
        self.assertIsNone(self.client.get("/auth/session", headers=cookie).json()["username"])
        change = {"password": GOOD["password"], "new_password": "another river 7"}
        self.assertEqual(self.client.post("/auth/password", json=change, headers=cookie).status_code, 401)
        self.assertEqual(self.client.post("/auth/logout", headers=cookie).status_code, 204)
        self.assertIsNotNone(self.store.session(token))

    def test_a_token_in_the_header_is_refused(self):
        token = self.register()
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/owner", headers={"X-Workspace-Key": token}).status_code, 401)

    def test_another_site_cannot_act_for_the_visitor(self):
        token = self.register()
        owner, change = self.owner(token), {"password": GOOD["password"], "new_password": "another river 7"}
        for origin in ("https://evil.example", "null", "http://localhost.evil.example", "https://localhost", "http://127.0.0.1.evil.example:80"):
            for path, body in (("password", change), ("delete", {"password": GOOD["password"]}), ("logout", None), ("login", GOOD), ("register", GOOD)):
                self.assertEqual(self.post(path, body, token, Origin=origin).status_code, 403, (origin, path))
            self.assertEqual(self.client.get("/owner", headers=self.headers(token) | {"Origin": origin}).status_code, 403)
        self.assertEqual(self.owner(token), owner)
        self.assertEqual(self.client.get("/owner", headers=self.headers(token) | {"Origin": "http://localhost:5173"}).json(), owner)

    def test_only_the_named_page_is_trusted_once_it_is_named(self):
        token = self.register()
        for allowed, origin, status in (
            ("https://www.example.org", "https://www.example.org", 200), ("https://www.example.org", "http://localhost:5173", 403),
            ("https://www.example.org, *", "https://evil.example", 403), ("*", "https://evil.example", 403), ("*", "http://127.0.0.1:5173", 200),
        ):
            with patch.dict(os.environ, {"FACTSHIELD_ALLOWED_ORIGINS": allowed}):
                reply = self.client.get("/owner", headers=self.headers(token) | {"Origin": origin})
            self.assertEqual(reply.status_code, status, (allowed, origin))

    def test_a_session_that_is_over_loses_its_cookie(self):
        token = self.register()
        self.now[0] += accounts.SESSION_SECONDS
        for reply in (self.client.get("/owner", headers=self.headers(token)), self.client.get("/auth/session", headers=self.headers(token))):
            _, value, attributes = self.cookie(reply)
            self.assertEqual((value.strip('"'), "max-age=0" in attributes), ("", True))
        self.assertEqual(self.client.get("/auth/session", headers=self.headers(token)).json(), {"username": None})

    def test_a_reload_finds_the_session_and_signing_out_ends_it(self):
        token = self.register()
        self.assertEqual(self.client.get("/auth/session", headers=self.headers(token)).json(), {"username": "Kavi"})
        reply = self.post("logout", key=token)
        self.assertEqual((reply.status_code, "max-age=0" in self.cookie(reply)[2], self.owner(token)), (204, True, 401))


class CorsTests(unittest.TestCase):
    def ask(self, allowed, origin, method="GET"):
        with patch.dict(os.environ, {"FACTSHIELD_ALLOWED_ORIGINS": allowed}):
            app = FastAPI()
            app.add_middleware(Cors)
            app.get("/x")(lambda: 1)
            headers = {"Origin": origin} | ({"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "X-Workspace-Key"} if method == "OPTIONS" else {})
            reply = TestClient(app).request(method, "/x", headers=headers)
        return reply.headers.get("access-control-allow-origin"), reply.headers.get("access-control-allow-credentials")

    def test_cookies_are_offered_only_to_trusted_pages(self):
        page, local, evil = "https://www.example.org", "http://localhost:5173", "https://evil.example"
        for allowed, origin, expected in (
            ("", local, (local, "true")), ("", evil, ("*", None)), ("*", local, (local, "true")), ("*", evil, ("*", None)),
            (page, page, (page, "true")), (page, local, (None, None)), (page, evil, (None, None)), (f"{page},*", evil, ("*", None)),
        ):
            for method in ("GET", "OPTIONS"):
                found = self.ask(allowed, origin, method)
                if expected == (None, None):
                    self.assertIsNone(found[0], (allowed, origin, method))
                else:
                    self.assertEqual(found, expected, (allowed, origin, method))


class DeletedWorkspaceTests(unittest.TestCase):
    def test_only_the_cases_of_that_workspace_are_deleted(self):
        store = CaseStore()
        mine, yours = case(), case()
        yours.id = "inv_yours"
        store.save("me", mine)
        store.save("you", yours)
        store.share("me", mine.id)
        store.delete_all("me")
        self.assertEqual((store.list("me"), len(store.list("you"))), ([], 1))
        self.assertEqual(store._db.connection.execute("SELECT COUNT(*) FROM shares").fetchone()[0], 0)


class RealHashTests(unittest.TestCase):
    def test_the_real_settings_work(self):
        store = AccountStore()
        account = store.create("one", "கடவுச்சொல் 42", "owner")
        self.assertEqual((store.check("one", "கடவுச்சொல் 42"), store.check("one", "x"), store.check("two", "x")), (account, None, None))


class OldRecordTests(unittest.TestCase):
    def test_old_records_are_for_the_admin_once_there_is_a_key(self):
        old = {"id": 1, "news_text": "old", "prediction": "REAL", "created_at": "2026-10-08T00:00:00+00:00"}
        client, key = TestClient(main.app), "x" * 20
        with patch.object(main, "predictions_db", [old]), patch.object(main, "verifications_db", [old]):
            for path in ("/history", "/verify/history"):
                for configured, sent, count in (("", "", 1), (key, "", 0), (key, "y" * 20, 0), (key, key, 1)):
                    with patch.dict(os.environ, {"FACTSHIELD_ADMIN_KEY": configured}):
                        items = client.get(path, headers={"X-Admin-Key": sent, "X-Workspace-Key": KEY}).json()["items"]
                    self.assertEqual(len(items), count, (path, configured, sent))

    def test_the_shared_profile_names_nobody(self):
        self.assertEqual(TestClient(main.app).get("/auth/me").json()["role"], "guest")


if __name__ == "__main__":
    unittest.main()
