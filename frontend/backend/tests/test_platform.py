"""Privacy and limits of the existing endpoints. Data files are replaced, so real records are not touched."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import main
from app.limits import BodyLimit, RateLimiter, client_address, limiter
from app.rag.http_client import FetchError, Response
from app.rag.models import FailureReason

ME, YOU = {"X-Workspace-Key": "a" * 40}, {"X-Workspace-Key": "b" * 40}


class PlatformTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        old = {"id": 1, "news_text": "old", "prediction": "REAL", "created_at": "2026-10-08T00:00:00+00:00"}
        for name, value in (("predictions_db", [old]), ("verifications_db", []), ("activity_db", [])):
            patcher = patch.object(main, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(main, "save_json_list")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(main.app)

    def texts(self, headers=None):
        return [item["news_text"] for item in self.client.get("/history", headers=headers).json()["items"]]

    def test_history_is_private_and_old_records_stay(self):
        made = self.client.post("/predict", json={"news_text": "mine"}, headers=ME).json()
        self.assertNotIn("owner", made)
        self.assertEqual((self.texts(ME), self.texts(YOU), self.texts()), (["mine", "old"], ["old"], ["old"]))
        self.assertNotIn("owner", self.client.get("/history", headers=ME).text)
        path = f"/history/{made['id']}"
        self.assertEqual(self.client.get(path, headers=YOU).json(), {"detail": "Prediction not found"})
        self.assertEqual(self.client.delete(path, headers=YOU).json()["message"], "Prediction not found")
        self.assertEqual(self.client.get("/dashboard/stats", headers=YOU).json()["total_predictions"], 1)
        self.assertEqual(self.client.delete(path, headers=ME).json()["message"], "Prediction deleted")
        self.assertEqual(self.texts(ME), ["old"])

    def test_old_records_can_be_deleted_only_by_an_admin(self):
        for headers in (None, ME, {"X-Admin-Key": "y" * 20}):
            self.assertEqual(self.client.delete("/history/1", headers=headers).status_code, 403)
        self.assertEqual(self.texts(), ["old"])
        with patch.dict(os.environ, {"FACTSHIELD_ADMIN_KEY": "x" * 20}):
            self.assertEqual(self.client.delete("/history/1", headers={"X-Admin-Key": "x" * 20}).status_code, 200)
        self.assertEqual(self.texts(), [])

    def test_verifications_are_private(self):
        with patch.object(main, "generate_evidence_json", return_value={"claims": []}):
            self.assertEqual(self.client.post("/verify", json={"claim": "The bridge opened."}, headers=ME).status_code, 200)
        self.assertEqual(len(self.client.get("/verify/history", headers=ME).json()["items"]), 1)
        self.assertEqual(self.client.get("/verify/history", headers=YOU).json()["items"], [])

    def test_admin_is_closed_without_the_key(self):
        paths = ("/admin/stats", "/admin/users", "/admin/activity")
        key = "x" * 20
        for configured, sent, status in (("", "", 403), ("short", "short", 403), (key, "", 403), (key, "y" * 20, 403), (key, key, 200)):
            with patch.dict(os.environ, {"FACTSHIELD_ADMIN_KEY": configured}):
                replies = {self.client.get(path, headers={"X-Admin-Key": sent}).status_code for path in paths}
            self.assertEqual(replies, {status}, (configured, sent))

    def test_one_visitor_cannot_change_the_shared_profile(self):
        reply = self.client.put("/auth/me", json={"full_name": "Eve", "email": "eve@example.com"})
        self.assertEqual(reply.json()["full_name"], "Eve")
        self.assertNotIn("Eve", self.client.get("/auth/me").text)

    def test_cors_has_no_credentials(self):
        reply = self.client.get("/", headers={"Origin": "https://evil.example"})
        self.assertNotIn("access-control-allow-credentials", reply.headers)

    def test_every_reply_has_security_headers(self):
        for path, status in (("/features", 200), ("/admin/stats", 403), ("/missing", 404)):
            reply = self.client.get(path)
            self.assertEqual(reply.status_code, status)
            self.assertEqual(
                [reply.headers.get(name) for name in ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy", "Cache-Control")],
                ["nosniff", "DENY", "no-referrer", "no-store"],
            )
        reply = self.client.post("/predict", content=b"x" * 1_100_000)
        self.assertEqual((reply.status_code, reply.headers["X-Content-Type-Options"]), (413, "nosniff"))

    def test_large_bodies_are_refused(self):
        self.assertEqual(self.client.post("/predict", json={"news_text": "x" * 1_100_000}).status_code, 413)
        chunks = (b"x" * 300_000 for _ in range(5))
        self.assertEqual(self.client.post("/predict", content=chunks).status_code, 413)

    def test_body_limit_passes_the_body_on(self):
        app = FastAPI()
        app.add_middleware(BodyLimit, max_bytes=50)

        @app.post("/echo")
        def echo(data: dict):
            return data

        self.assertEqual(TestClient(app).post("/echo", json={"a": "b"}).json(), {"a": "b"})

    def test_features(self):
        self.assertEqual(self.client.get("/features").json(), {
            "investigations": main.rag_enabled(), "accounts": main.rag_enabled(), "radar": False,
            "password_reset": False,
        })

    def test_url_prediction_uses_the_safe_client(self):
        body = ("<title>T</title><article>" + "The council approved the new bridge on Monday after a long debate. " * 8 + "</article>").encode()
        page = Response("https://news.example/final", 200, {"content-type": "text/html"}, body)
        with patch.object(main, "_page_client", return_value=SimpleNamespace(get=lambda url: page)):
            data = self.client.post("/predict/url", json={"url": "https://news.example/a"}).json()
        self.assertEqual((data["source_url"], data["source_title"]), ("https://news.example/final", "T"))
        self.assertIn("council approved", data["news_text"])
        self.assertEqual(self.client.post("/predict/url", json={"url": "http://127.0.0.1/"}).json()["explanation"],
                         "The provided URL is not a valid public webpage.")
        for reason, words in ((FailureReason.ROBOTS_DISALLOWED, "does not allow"), (FailureReason.TIMEOUT, "too long"),
                              (FailureReason.SERVER_ERROR, "Unable to fetch")):
            def fail(url, reason=reason):
                raise FetchError(reason)
            with patch.object(main, "_page_client", return_value=SimpleNamespace(get=fail)):
                self.assertIn(words, self.client.post("/predict/url", json={"url": "https://x.example/"}).json()["explanation"])


class LimiterTests(unittest.TestCase):
    def test_window(self):
        now = [0.0]
        limits = RateLimiter(lambda: now[0])
        self.assertEqual([limits.check("a", 2, 10), limits.check("a", 2, 10), limits.check("a", 2, 10)], [None, None, 10])
        self.assertIsNone(limits.check("b", 2, 10))
        now[0] = 10
        self.assertIsNone(limits.check("a", 2, 10))

    def test_forwarded_addresses_are_trusted_only_as_declared(self):
        request = SimpleNamespace(headers={"x-forwarded-for": "6.6.6.6, 1.2.3.4"}, client=SimpleNamespace(host="10.0.0.1"))
        for hops, expected in (("", "10.0.0.1"), ("0", "10.0.0.1"), ("1", "1.2.3.4"), ("5", "10.0.0.1"), ("x", "10.0.0.1")):
            with patch.dict(os.environ, {"FACTSHIELD_PROXY_HOPS": hops}):
                self.assertEqual(client_address(request), expected)


if __name__ == "__main__":
    unittest.main()
