"""Forgotten passwords. Mail goes to a list, or to a small server on this computer, never to the internet."""

from __future__ import annotations

import json
import os
import re
import socketserver
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import accounts, workspace
from app.accounts import CONFIRM_SECONDS, RESET_SECONDS, AccountStore
from app.limits import limiter
from app.mail import BrevoMailer, MailError, SmtpMailer, is_address, is_page_url, mailer
from tests.test_accounts import GOOD, KEY

ADDRESS, NEW = "kavi@example.org", "another river 7"
SETTINGS = {
    "FACTSHIELD_SMTP_HOST": "mail.example.org", "FACTSHIELD_MAIL_FROM": "facts@example.org", "FACTSHIELD_PAGE_URL": "https://www.example.org",
}


class FakeMailer:
    def __init__(self):
        self.sent, self.error = [], None

    def send(self, to, subject, text):
        if self.error:
            raise self.error
        self.sent.append((to, subject, text))


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.addCleanup(limiter.reset)
        real = accounts.hashlib.scrypt
        for patcher in (
            patch.object(accounts.hashlib, "scrypt", lambda *a, **k: real(*a, **(k | {"n": 2, "p": 1}))), patch.dict(os.environ, SETTINGS),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.now, self.mail = [1_800_000_000.0], FakeMailer()
        self.store = AccountStore(clock=lambda: self.now[0])
        before = workspace._accounts
        self.addCleanup(lambda: workspace.use_accounts(before))
        workspace.use_accounts(lambda: self.store)
        app = FastAPI()
        app.include_router(accounts.router)
        app.dependency_overrides |= {accounts.get_accounts: lambda: self.store, accounts.get_mailer: lambda: self.mail}
        self.client = TestClient(app, base_url="http://localhost")
        self.other = TestClient(app, base_url="http://localhost")
        self.assertEqual(self.client.post("/auth/register", json=GOOD, headers={"X-Workspace-Key": KEY}).status_code, 201)

    def post(self, path, body, client=None, **headers):
        return (client or self.client).post(f"/auth/{path}", json=body, headers={"X-Workspace-Key": "session"} | headers)

    def link(self, page):
        to, _, text = self.mail.sent[-1]
        found = re.search(rf"https://www\.example\.org/{page}#token=([\w-]+)", text)
        self.assertIsNotNone(found, text)
        return to, found[1]

    def add_address(self, address=ADDRESS):
        self.assertEqual(self.post("email", {"password": GOOD["password"], "email": address}).status_code, 202)
        to, token = self.link("confirm-email")
        self.assertEqual(to, address)
        self.assertEqual(self.post("email/confirm", {"token": token}, self.other).status_code, 200)

    def reset_token(self):
        limiter.reset()
        self.assertEqual(self.post("forgot", {"username": "KAVI"}, self.other).status_code, 202)
        return self.link("reset-password")[1]

    def signs_in(self, password):
        limiter.reset()
        return self.other.post("/auth/login", json=GOOD | {"password": password}).status_code == 200

    def test_a_forgotten_password_is_replaced_and_every_browser_signed_out(self):
        self.add_address()
        token = self.reset_token()
        self.assertEqual(self.post("reset", {"token": token, "new_password": NEW}, self.other).status_code, 204)
        self.assertEqual(self.client.get("/auth/session", headers={"X-Workspace-Key": "session"}).json(), {"username": None})
        self.assertEqual((self.signs_in(GOOD["password"]), self.signs_in(NEW)), (False, True))
        self.assertIn("was changed", self.mail.sent[-1][1])

    def test_a_link_works_once_and_not_for_long(self):
        self.assertLessEqual(accounts.RESET_SECONDS, 3600)
        self.add_address()
        token = self.reset_token()
        self.assertEqual(self.post("reset", {"token": token, "new_password": NEW}).status_code, 204)
        self.assertEqual(self.post("reset", {"token": token, "new_password": "third river 99"}).status_code, 400)
        token = self.reset_token()
        self.now[0] += RESET_SECONDS
        self.assertEqual(self.post("reset", {"token": token, "new_password": "third river 99"}).status_code, 400)
        self.assertTrue(self.signs_in(NEW))

    def test_two_requests_cannot_use_one_link(self):
        self.add_address()
        token, results = self.reset_token(), []
        threads = [threading.Thread(target=lambda n=n: results.append(self.store.reset_password(token, f"river number {n}"))) for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(result is not None for result in results), 1)

    def test_a_newer_link_or_a_new_password_ends_older_links(self):
        self.add_address()
        first, second = self.reset_token(), self.reset_token()
        self.assertEqual(self.post("reset", {"token": first, "new_password": NEW}).status_code, 400)
        self.post("password", {"password": GOOD["password"], "new_password": NEW})
        self.assertEqual(self.post("reset", {"token": second, "new_password": "third river 99"}).status_code, 400)

    def test_a_refused_password_does_not_use_the_link_up(self):
        self.add_address()
        token = self.reset_token()
        for bad in ("short", "kavi12345678", "aaaaaaaaaaaa"):
            self.assertEqual(self.post("reset", {"token": token, "new_password": bad}).status_code, 422)
        self.assertEqual(self.post("reset", {"token": token, "new_password": NEW}).status_code, 204)

    def test_nobody_learns_which_accounts_exist(self):
        without = self.post("forgot", {"username": "Kavi"})  # exists, but has no address
        self.add_address()
        sent = len(self.mail.sent)
        known, unknown = self.post("forgot", {"username": "Kavi"}), self.post("forgot", {"username": "nobody"})
        self.assertEqual({(reply.status_code, reply.text) for reply in (without, known, unknown)}, {(202, known.text)})
        self.assertEqual(len(self.mail.sent), sent + 1)
        self.mail.error = MailError("SMTPServerDisconnected")
        self.assertEqual(self.post("forgot", {"username": "Kavi"}).text, known.text)
        for name in ("Kavi", "nobody"):
            limiter.reset()
            codes = [self.post("forgot", {"username": name}).status_code for _ in range(4)]
            self.assertEqual(codes, [202, 202, 202, 429], name)

    def test_only_a_confirmed_address_gets_a_link(self):
        self.post("email", {"password": GOOD["password"], "email": ADDRESS})
        _, token = self.link("confirm-email")
        self.post("forgot", {"username": "Kavi"})
        self.assertEqual(len(self.mail.sent), 1)
        self.assertEqual(self.client.get("/auth/email", headers={"X-Workspace-Key": "session"}).json(), {"email": None})
        # A link for one purpose is not good for the other, and it ends too.
        self.assertEqual(self.post("reset", {"token": token, "new_password": NEW}).status_code, 400)
        self.now[0] += CONFIRM_SECONDS
        self.assertEqual(self.post("email/confirm", {"token": token}).status_code, 400)

    def test_adding_an_address_needs_the_password_and_a_session(self):
        self.assertEqual(self.post("email", {"password": "wrong", "email": ADDRESS}).status_code, 403)
        self.assertEqual(self.post("email", {"password": GOOD["password"], "email": ADDRESS}, self.other).status_code, 401)
        for bad in ("kavi", "a@b", "a@b.c\nBcc: x@y.org", "a@b.org,c@d.org", "a b@c.org", "<a@b.org>"):
            limiter.reset()
            self.assertEqual(self.post("email", {"password": GOOD["password"], "email": bad}).status_code, 422, bad)
        self.assertEqual(self.mail.sent, [])

    def test_a_changed_or_removed_address_ends_its_links(self):
        self.add_address()
        old = self.reset_token()
        self.add_address("new@example.org")
        self.assertEqual(self.post("reset", {"token": old, "new_password": NEW}).status_code, 400)
        self.assertEqual(self.client.get("/auth/email", headers={"X-Workspace-Key": "session"}).json(), {"email": "new@example.org"})
        last = self.reset_token()
        self.assertEqual(self.post("email/remove", {"password": GOOD["password"]}).status_code, 204)
        self.assertEqual(self.post("reset", {"token": last, "new_password": NEW}).status_code, 400)
        self.assertIsNone(self.store.recovery_address("kavi"))

    def test_only_hashes_of_links_are_stored_and_nothing_is_logged(self):
        self.add_address()
        with patch("builtins.print") as log:
            token = self.reset_token()
            self.mail.error = MailError("SMTPServerDisconnected")
            self.post("forgot", {"username": "Kavi"})
        self.assertNotIn(token, "\n".join(self.store._db.connection.iterdump()))
        for secret in (token, ADDRESS, "Kavi"):
            self.assertNotIn(secret, str(log.call_args_list))

    def test_another_site_cannot_start_any_of_it(self):
        for path, body in (("forgot", {"username": "Kavi"}), ("reset", {"token": "t" * 43, "new_password": NEW}),
                           ("email", {"password": "x", "email": ADDRESS}), ("email/confirm", {"token": "t" * 43}), ("email/remove", {"password": "x"})):
            self.assertEqual(self.post(path, body, Origin="https://evil.example").status_code, 403, path)

    def test_without_a_mail_server_it_says_so_for_every_name(self):
        self.mail = None
        for name in ("Kavi", "nobody"):
            self.assertEqual(self.post("forgot", {"username": name}).status_code, 503)

    def test_deleting_the_account_deletes_the_address(self):
        self.add_address()
        self.reset_token()
        self.post("delete", {"password": GOOD["password"]})
        for table in ("account_emails", "mail_tokens", "sessions"):
            self.assertEqual(self.store._one(f"SELECT COUNT(*) FROM {table}")[0], 0)


class MailServer(socketserver.StreamRequestHandler):
    """Enough of a mail server to receive one message on this computer."""

    def handle(self):
        self.wfile.write(b"220 test\r\n")
        while line := self.rfile.readline():
            word = line[:4].upper()
            if word == b"DATA":
                self.wfile.write(b"354 go\r\n")
                body = b""
                while not body.endswith(b"\r\n.\r\n"):
                    body += self.rfile.readline()
                self.server.received.append(body.decode())
            self.wfile.write(b"221 bye\r\n" if word == b"QUIT" else b"250 ok\r\n")
            if word == b"QUIT":
                return


class MailTests(unittest.TestCase):
    def serve(self):
        server = socketserver.TCPServer(("127.0.0.1", 0), MailServer)
        server.received = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_a_message_arrives_as_written(self):
        server = self.serve()
        SmtpMailer("127.0.0.1", server.server_address[1], "facts@example.org").send(ADDRESS, "Reset", "https://www.example.org/reset-password#token=abc")
        self.assertIn(f"To: {ADDRESS}", server.received[0])
        self.assertIn("#token=abc", server.received[0].replace("=3D", "="))

    def test_a_remote_server_without_encryption_gets_nothing(self):
        server = self.serve()
        with patch("app.mail.LOCAL", set()), self.assertRaises(MailError):
            SmtpMailer("127.0.0.1", server.server_address[1], "facts@example.org", "user", "made-up").send(ADDRESS, "Reset", "x")
        self.assertEqual(server.received, [])

    def test_a_failure_never_names_the_address_or_the_password(self):
        with self.assertRaises(MailError) as caught:
            SmtpMailer("127.0.0.1", 1, "facts@example.org", "user", "made-up", timeout=1).send(ADDRESS, "Reset", "x")
        self.assertEqual(str(caught.exception), "ConnectionRefusedError")

    def test_it_is_off_until_the_settings_are_complete(self):
        self.assertIsNotNone(mailer(SETTINGS))
        self.assertIsNone(mailer({}))
        for change in ({"FACTSHIELD_MAIL_FROM": "x"}, {"FACTSHIELD_PAGE_URL": ""}, {"FACTSHIELD_PAGE_URL": "http://www.example.org"}, {"FACTSHIELD_SMTP_PORT": "x"}):
            self.assertIsNone(mailer(SETTINGS | change), change)
        self.assertEqual([is_page_url(url) for url in ("http://localhost:5173", "https://a.org/base", "https://a@b.org", "https://a.org/?x", "x")], [True, True, False, False, False])
        self.assertTrue(is_address("a.b+c@mail.example.co.in"))


class BrevoTests(unittest.TestCase):
    """The request that Brevo documents. It goes to a server on this computer, never to Brevo."""

    def serve(self, status: int):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((dict(self.headers), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(status)
                self.send_header("Location", "/again")
                self.end_headers()
                self.wfile.write(b'{"messageId": "made-up", "message": "about kavi@example.org"}')

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return BrevoMailer("made-up-key", "facts@example.org", url=f"http://127.0.0.1:{server.server_port}/v3/smtp/email", timeout=5), received

    def test_the_message(self):
        sender, received = self.serve(201)
        sender.send(ADDRESS, "Reset", "Open https://www.example.org/reset-password#token=a<b\nThank you")
        headers, body = received[0]
        self.assertEqual(headers["api-key"], "made-up-key")
        self.assertEqual((body["to"], body["sender"]["email"], body["subject"]), ([{"email": ADDRESS}], "facts@example.org", "Reset"))
        self.assertIn("#token=a<b", body["textContent"])
        self.assertIn("#token=a&lt;b", body["htmlContent"])
        self.assertNotIn("href", body["htmlContent"])

    def test_every_other_answer_is_an_error_and_is_sent_once(self):
        for status in (200, 307, 400, 401, 429, 500):
            sender, received = self.serve(status)
            with self.subTest(status=status), self.assertRaises(MailError) as caught:
                sender.send(ADDRESS, "Reset", "x")
            self.assertEqual((str(caught.exception), len(received)), (f"Brevo answered with status {status}", 1))

    def test_errors_and_descriptions_hide_the_key(self):
        sender = BrevoMailer("made-up-key", "facts@example.org", url="http://127.0.0.1:1/", timeout=1)
        with self.assertRaises(MailError) as caught:
            sender.send(ADDRESS, "Reset", "x")
        self.assertNotIn("made-up-key", f"{caught.exception} {sender!r}")

    def test_the_setting(self):
        settings = {key: value for key, value in SETTINGS.items() if key != "FACTSHIELD_SMTP_HOST"} | {"FACTSHIELD_BREVO_API_KEY": "k"}
        self.assertIsInstance(mailer(settings), BrevoMailer)
        self.assertIsNone(mailer(settings | {"FACTSHIELD_MAIL_FROM": ""}))
        self.assertIsNone(mailer(settings | SETTINGS))


if __name__ == "__main__":
    unittest.main()
