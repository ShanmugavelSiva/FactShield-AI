"""The backend behind the website's proxy, see app/proxy.py and frontend/api/proxy.js."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from app import main
from app.limits import client_address, limit, limiter
from app.proxy import CLIENT_HEADER, PROXY_HEADER, ProxyOnly

SECRET = "m" * 40


class ProxyTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.addCleanup(limiter.reset)
        app = FastAPI()
        app.add_middleware(ProxyOnly)
        app.get("/health")(lambda: "ok")

        @app.get("/who", dependencies=[Depends(limit("proxy-test", 2, 100))])
        def who(request: Request):
            return client_address(request)

        self.client = TestClient(app)

    def ask(self, path="/who", **headers):
        return self.client.get(path, headers={name.replace("_", "-"): value for name, value in headers.items()})

    def behind(self):
        return patch.dict(os.environ, {"FACTSHIELD_PROXY_SECRET": SECRET})

    def test_nothing_changes_without_the_setting(self):
        with patch.dict(os.environ, {"FACTSHIELD_PROXY_SECRET": ""}):
            reply = self.ask(**{CLIENT_HEADER: "203.0.113.9"})
        self.assertEqual((reply.status_code, reply.json()), (200, "testclient"))

    def test_only_the_proxy_gets_in(self):
        with self.behind():
            for value in ({}, {PROXY_HEADER: "wrong"}, {PROXY_HEADER: SECRET + "x"}, {PROXY_HEADER: ""}):
                self.assertEqual(self.ask(**value).status_code, 403, value)
            twice = self.client.get("/who", headers=[(PROXY_HEADER, SECRET), (PROXY_HEADER, "x")])
            self.assertEqual(twice.status_code, 403)
            self.assertEqual(self.ask(**{PROXY_HEADER: SECRET}).status_code, 200)
            self.assertEqual(self.ask("/health").status_code, 200)

    def test_each_visitor_has_an_own_limit_that_no_header_changes(self):
        with self.behind():
            def visit(address, **more):
                return self.ask(**{PROXY_HEADER: SECRET, CLIENT_HEADER: address}, **more).status_code

            self.assertEqual([visit("203.0.113.9", x_forwarded_for=f"1.1.1.{n}") for n in range(3)], [200, 200, 429])
            self.assertEqual(visit("2001:db8::1"), 200)
            # Without a usable address all share one limit, instead of having none.
            self.assertEqual([visit(value) for value in ("", "x", "1.2.3.4, 5.6.7.8")], [200, 200, 429])

    def test_the_real_server_is_closed_too(self):
        with self.behind():
            client = TestClient(main.app)
            for path in ("/", "/docs", "/features", "/history"):
                self.assertEqual(client.get(path).status_code, 403, path)
            self.assertEqual(client.get("/features", headers={PROXY_HEADER: SECRET}).status_code, 200)
            self.assertEqual(client.get("/health").status_code, 200)


if __name__ == "__main__":
    unittest.main()
