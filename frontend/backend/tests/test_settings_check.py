"""Tests for the settings check. No setting of this computer is read and nothing is contacted."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.settings_check import ERROR, find_problems, main, refuse_unsafe_settings

SECRET = "a-made-up-admin-value-for-tests"
GOOD = {
    "FACTSHIELD_PRODUCTION": "true", "GEMINI_API_KEY": "made-up", "FACTSHIELD_ADMIN_KEY": SECRET,
    "DATABASE_URL": "postgresql://someone:made-up@db.example.org/facts?sslmode=require",
    "FACTSHIELD_ALLOWED_ORIGINS": "https://www.example.org", "FACTSHIELD_PROXY_HOPS": "1",
    "FACTSHIELD_SMTP_HOST": "mail.example.org", "FACTSHIELD_SMTP_USER": "made-up", "FACTSHIELD_SMTP_PASSWORD": "made-up",
    "FACTSHIELD_MAIL_FROM": "facts@example.org", "FACTSHIELD_PAGE_URL": "https://www.example.org",
}


def errors(**changes) -> set[str]:
    environment = {key: value for key, value in (GOOD | changes).items() if value is not None}
    return {problem.setting for problem in find_problems(environment) if problem.level == ERROR}


class SettingsTests(unittest.TestCase):
    def test_local_use_needs_no_setting(self):
        refuse_unsafe_settings({})
        refuse_unsafe_settings({"FACTSHIELD_PRODUCTION": "false", "FACTSHIELD_ALLOWED_ORIGINS": "*"})

    def test_good_settings_have_no_problem(self):
        self.assertEqual(find_problems(GOOD), [])
        refuse_unsafe_settings(GOOD)

    def test_unsafe_settings_are_errors(self):
        for name, values in {
            "FACTSHIELD_ALLOWED_ORIGINS": [
                None, "*", "http://www.example.org", "https://www.example.org/", "https://localhost:5173",
                "https://*.example.org", "https://www.example.org,*", "https://[broken", "https://a@example.org",
            ],
            "FACTSHIELD_ADMIN_KEY": [None, "short"],
            "DATABASE_URL": [None, "mysql://db.example.org/x", "postgresql://"],
            "FACTSHIELD_OLLAMA_URL": ["http://embeddings.example.org", "embeddings.example.org"],
            "FACTSHIELD_PROXY_HOPS": ["one", "-1", "²"],
            "FACTSHIELD_PRODUCTION": ["ture"],
            "FACTSHIELD_MAIL_FROM": [None, "facts", "a@b.org\nBcc: c@d.org"],
            "FACTSHIELD_PAGE_URL": [None, "http://www.example.org", "http://localhost:5173", "https://other.example.org"],
            "FACTSHIELD_SMTP_PORT": ["x", "0", "70000"],
            "FACTSHIELD_EMBEDDING_API": ["other"], "FACTSHIELD_EMBEDDING_DIMENSIONS": ["0", "x"],
        }.items():
            for value in values:
                with self.subTest(setting=name, value=value):
                    self.assertEqual(errors(**{name: value}), {name})

    def test_a_disk_can_replace_the_database(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(errors(DATABASE_URL=None, FACTSHIELD_RAG_DATA=folder), set())
            self.assertEqual(errors(DATABASE_URL=None, FACTSHIELD_RAG_DATA=f"{folder}/missing"), {"FACTSHIELD_RAG_DATA"})

    def test_without_mail_only_a_warning(self):
        self.assertEqual(errors(FACTSHIELD_SMTP_HOST=None, FACTSHIELD_MAIL_FROM=None, FACTSHIELD_PAGE_URL=None), set())

    def test_the_history_of_a_public_server_is_on_its_disk(self):
        with tempfile.TemporaryDirectory() as folder:
            environment = {"PATH": os.environ.get("PATH", ""), "FACTSHIELD_RAG_DATA": folder} | {
                key: GOOD[key] for key in ("FACTSHIELD_PRODUCTION", "FACTSHIELD_ADMIN_KEY", "FACTSHIELD_ALLOWED_ORIGINS")
            }
            code = "import app.main as m; from fastapi.testclient import TestClient; r = TestClient(m.app).get('/health'); print(m.DATA_DIR, r.headers['strict-transport-security'])"
            done = subprocess.run(
                [sys.executable, "-B", "-W", "ignore", "-c", code], cwd=Path(__file__).resolve().parents[1], env=environment,
                capture_output=True, text=True, timeout=120,
            )
        self.assertEqual(done.stdout.strip().splitlines()[-1], f"{folder} max-age=31536000", done.stderr[-500:])

    def test_the_proxy_secret(self):
        self.assertEqual(errors(FACTSHIELD_PROXY_SECRET="a" * 32), set())
        for bad in ("a" * 31, "a" * 31 + "\u00e9", "a" * 20 + " " + "a" * 20):
            self.assertEqual(errors(FACTSHIELD_PROXY_SECRET=bad), {"FACTSHIELD_PROXY_SECRET"})

    def test_brevo_or_smtp_but_not_both(self):
        self.assertEqual(errors(FACTSHIELD_BREVO_API_KEY="k"), {"FACTSHIELD_BREVO_API_KEY"})
        self.assertEqual(errors(FACTSHIELD_BREVO_API_KEY="k", FACTSHIELD_SMTP_HOST=None), set())
        self.assertEqual(errors(FACTSHIELD_BREVO_API_KEY="k", FACTSHIELD_SMTP_HOST=None, FACTSHIELD_MAIL_FROM=None), {"FACTSHIELD_MAIL_FROM"})

    def test_several_processes_are_refused(self):
        with self.assertRaisesRegex(RuntimeError, "Only one is supported"):
            refuse_unsafe_settings(GOOD, processes=2)

    def test_a_typing_mistake_does_not_switch_the_protection_off(self):
        with self.assertRaises(RuntimeError):
            refuse_unsafe_settings(GOOD | {"FACTSHIELD_PRODUCTION": "ture"})

    def test_values_are_never_shown(self):
        bad = GOOD | {
            "DATABASE_URL": "mysql://someone:hidden-1@db.example.org/x", "FACTSHIELD_ADMIN_KEY": "hidden-2",
            "GEMINI_API_KEY": "hidden-3", "FACTSHIELD_OLLAMA_URL": "http://hidden-4.example", "FACTSHIELD_OLLAMA_TOKEN": "hidden-5",
            "FACTSHIELD_ALLOWED_ORIGINS": "http://hidden-6.example", "FACTSHIELD_PROXY_HOPS": "hidden-7",
        }
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["--production"], bad), 1)
            with self.assertRaises(RuntimeError) as raised:
                refuse_unsafe_settings(bad)
        self.assertNotIn("hidden", output.getvalue() + str(raised.exception))

    def test_the_real_server_refuses_to_start(self):
        with tempfile.TemporaryDirectory() as folder:
            environment = {"PATH": os.environ.get("PATH", ""), "FACTSHIELD_PRODUCTION": "true", "FACTSHIELD_RAG_DATA": folder}
            done = subprocess.run(
                [sys.executable, "-B", "-W", "ignore", "-c", "import app.main"], cwd=Path(__file__).resolve().parents[1],
                env=environment, capture_output=True, text=True, timeout=120,
            )
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("FACTSHIELD_PRODUCTION is on, but the settings are not safe", done.stderr)


if __name__ == "__main__":
    unittest.main()
