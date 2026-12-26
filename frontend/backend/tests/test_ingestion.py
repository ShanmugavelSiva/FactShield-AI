"""Phase 2 M1 tests: link resolving, safe fetching and extraction. No request leaves this machine."""

from __future__ import annotations

import base64
import gzip
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.rag.config import FetchLimits, IngestLimits
from app.rag.extractor import decode_html, extract, parse_page_date
from app.rag.http_client import (
    FetchError, Response, SafeClient, is_public_address, normalize_url, parse_robots, pinned_transport,
)
from app.rag.ingest import ArticleIngestor
from app.rag.models import Article, ExtractionStatus, FailureReason
from app.rag.resolver import LinkResolver
from app.rag.retriever import HybridRetriever
from app.rag.router import get_ingestor, get_retriever, router
from app.rag.store import EvidenceStore

PUBLIC = "93.184.216.34"
PAGE = "https://news.example/story"
GOOGLE_ID = "CBMieEFVX3lxTE13N1hITURiaURFb2pfMUFfWHprb3FE"
GOOGLE_LINK = f"https://news.google.com/rss/articles/{GOOGLE_ID}?oc=5"
EXECUTE = "https://news.google.com/_/DotsSplashUi/data/batchexecute"
GOOGLE_PAGE = f"https://news.google.com/articles/{GOOGLE_ID}?hl=en-US&gl=US&ceid=US:en"
ENGLISH = [
    "India won the men's T20 World Cup on Sunday, beating New Zealand by five wickets in the final in Ahmedabad.",
    "The captain said the team had prepared for eighteen months and thanked supporters across the country for their patience.",
    "Officials confirmed that 86,000 people attended the match, the largest crowd recorded at the tournament so far.",
    "A parade is planned in Mumbai on Wednesday, and the players will return to domestic cricket later in the month.",
]
TAMIL = [
    "இந்திய அணி டி20 உலகக் கோப்பையை மீண்டும் வென்று புதிய வரலாறு படைத்துள்ளது என்று ஐசிசி தெரிவித்துள்ளது.",
    "அகமதாபாத்தில் நடைபெற்ற இறுதிப் போட்டியில் நியூசிலாந்து அணியை இந்தியா ஐந்து விக்கெட் வித்தியாசத்தில் வீழ்த்தியது.",
    "இந்தப் போட்டியை நேரில் காண 86,000 ரசிகர்கள் மைதானத்திற்கு வந்ததாக அதிகாரிகள் உறுதிப்படுத்தியுள்ளனர்.",
    "வெற்றி பெற்ற வீரர்களுக்கு மும்பையில் புதன்கிழமை பாராட்டு விழா நடைபெறும் என்று அறிவிக்கப்பட்டுள்ளது.",
]


def page(paragraphs=ENGLISH, head="", title="India win the T20 World Cup"):
    body = "".join(f"<p>{text}</p>" for text in paragraphs)
    return (
        f'<html><head><title>{title} - Example News</title><meta property="og:site_name" content="Example News">'
        f'<meta property="og:title" content="{title}">{head}</head><body><nav>Home Sport Weather</nav>'
        f"<article><h1>{title}</h1>{body}</article><footer>Cookies and privacy</footer></body></html>"
    )


def dated(value):
    return f'<meta property="article:published_time" content="{value}">'


def reply(status=200, body="", **headers):
    values = {"content-type": "text/html; charset=utf-8"} | {k.replace("_", "-"): v for k, v in headers.items()}
    return Response("", status, values, body if isinstance(body, bytes) else body.encode())


class FakeWeb:
    """Serves queued replies by URL. The last reply for a URL repeats; unknown URLs give 404."""

    def __init__(self, replies, addresses=None):
        self.replies = {url: value if isinstance(value, list) else [value] for url, value in replies.items()}
        self.addresses = addresses or {}
        self.calls, self.sleeps, self.now = [], [], 1000.0

    def resolve(self, host):
        answer = self.addresses.get(host, [PUBLIC])
        if isinstance(answer, Exception):
            raise answer
        return answer.pop(0) if answer and isinstance(answer[0], list) else answer

    def transport(self, method, url, address, headers, body, max_bytes, limits):
        self.calls.append((method, url, address))
        queue = self.replies.get(url, [reply(404)])
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return Response(url, answer.status, answer.headers, answer.body)

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def client(self, **limits):
        return SafeClient(FetchLimits(**limits), self.transport, self.resolve, self.sleep, lambda: self.now)

    def ingestor(self):
        client = self.client()
        return ArticleIngestor(client, LinkResolver(client, clock=lambda: self.now))

    def pages(self):
        return [url for _, url, _ in self.calls if not url.endswith("/robots.txt")]


class Base(unittest.TestCase):
    def fails(self, reason, call, *args, **kwargs):
        with self.assertRaises(FetchError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.reason, reason)
        return caught.exception


class UrlSafetyTests(Base):
    def test_invalid_urls(self):
        for url in ("", "news", "ftp://a.example/x", "file:///etc/passwd", "javascript:alert(1)", "http://",
                    "http://a.example\\@b.example/", "http://a b.example/", "https://a.example/\r\nHost: x",
                    "http://a.example:99999/", "http://[::1/"):
            with self.subTest(url):
                self.fails(FailureReason.INVALID_URL, normalize_url, url)

    def test_credentials_and_unusual_ports_are_rejected(self):
        for url in ("http://user:pw@a.example/", "http://a.example:8000/", "https://a.example:80/"):
            with self.subTest(url):
                self.fails(FailureReason.UNSAFE_URL, normalize_url, url)

    def test_tamil_addresses_are_encoded(self):
        self.assertEqual(normalize_url("HTTPS://News.Example./செய்தி?q=1#top"),
                         "https://news.example/%E0%AE%9A%E0%AF%86%E0%AE%AF%E0%AF%8D%E0%AE%A4%E0%AE%BF?q=1")

    def test_only_public_addresses_are_accepted(self):
        for address in ("127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0",
                        "224.0.0.1", "240.0.0.1", "255.255.255.255", "::1", "::", "fe80::1", "fe80::1%en0", "fc00::1",
                        "fec0::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::",
                        "2001:0:4136:e378:8000:63bf:3fff:fdd2", "nonsense"):
            with self.subTest(address):
                self.assertFalse(is_public_address(address))
        for address in (PUBLIC, "2606:2800:220:1:248:1893:25c8:1946"):
            self.assertTrue(is_public_address(address))

    def test_private_hosts_are_never_contacted(self):
        web = FakeWeb({}, {"localhost": ["127.0.0.1"], "mixed.example": [PUBLIC, "10.0.0.5"], "2130706433": ["127.0.0.1"]})
        for url in ("http://localhost/", "http://mixed.example/", "http://2130706433/"):
            with self.subTest(url):
                self.fails(FailureReason.UNSAFE_URL, web.client().get, url)
        self.assertEqual(web.calls, [])

    def test_dns_rebinding_cannot_change_the_address(self):
        # The second answer is private. It must be checked too, never silently used.
        web = FakeWeb({"https://rebind.example/": reply(body="ok")}, {"rebind.example": [[PUBLIC], ["127.0.0.1"]]})
        client = web.client()
        client.send("GET", "https://rebind.example/")
        self.assertEqual(web.calls, [("GET", "https://rebind.example/", PUBLIC)])
        self.fails(FailureReason.UNSAFE_URL, client.send, "GET", "https://rebind.example/")
        self.assertEqual(len(web.calls), 1)

    def test_dns_failure(self):
        web = FakeWeb({}, {"gone.example": OSError("no such host")})
        self.fails(FailureReason.DNS_FAILED, web.client().get, "https://gone.example/")


class FetchTests(Base):
    def test_redirect_chain_is_followed_and_tamil_locations_work(self):
        tamil = "https://news.example/" + "செய்தி".encode().decode("latin-1")
        final = normalize_url("https://news.example/செய்தி")
        web = FakeWeb({
            "http://short.example/a": reply(301, location="https://news.example/b"),
            "https://news.example/b": reply(302, location=tamil), final: reply(body="ok"),
        })
        response = web.client().get("http://short.example/a")
        self.assertEqual((response.url, response.body), (final, b"ok"))

    def test_redirects_to_private_or_other_schemes_are_blocked(self):
        for target, reason in (("http://inside.example/", FailureReason.UNSAFE_URL),
                               ("http://169.254.169.254/latest/meta-data", FailureReason.UNSAFE_URL),
                               ("file:///etc/passwd", FailureReason.INVALID_URL)):
            with self.subTest(target):
                web = FakeWeb({PAGE: reply(302, location=target)},
                              {"inside.example": ["10.1.2.3"], "169.254.169.254": ["169.254.169.254"]})
                self.fails(reason, web.client().get, PAGE)
                self.assertEqual(web.pages(), [PAGE])

    def test_redirect_loop_stops(self):
        web = FakeWeb({PAGE: reply(302, location=PAGE)})
        self.fails(FailureReason.TOO_MANY_REDIRECTS, web.client(max_redirects=3).get, PAGE)
        self.assertEqual(len(web.pages()), 4)

    def test_client_errors_are_not_retried(self):
        for status, reason in ((401, "ACCESS_DENIED"), (402, "PAYWALLED"), (403, "ACCESS_DENIED"), (404, "NOT_FOUND"),
                               (410, "NOT_FOUND"), (418, "HTTP_ERROR"), (451, "ACCESS_DENIED")):
            with self.subTest(status):
                web = FakeWeb({PAGE: reply(status)})
                self.assertEqual(self.fails(FailureReason(reason), web.client().get, PAGE).status, status)
                self.assertEqual(len(web.pages()), 1)

    def test_429_starts_a_cooldown_for_that_host_only(self):
        later = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=120), usegmt=True)
        for header, low, high in (("30", 30, 30), (later, 110, 121), (None, 60, 60), ("999999", 3600, 3600)):
            with self.subTest(header):
                web = FakeWeb({PAGE: reply(429, **({"retry_after": header} if header else {})),
                               "https://other.example/": reply(body="ok")})
                client = web.client()
                error = self.fails(FailureReason.RATE_LIMITED, client.get, PAGE)
                self.assertTrue(low <= error.retry_after <= high, error.retry_after)
                self.fails(FailureReason.RATE_LIMITED, client.get, PAGE)
                self.assertEqual(len(web.pages()), 1)
                self.assertEqual(client.get("https://other.example/").body, b"ok")
                web.now += high + 1
                self.fails(FailureReason.RATE_LIMITED, client.get, PAGE)
                self.assertEqual(web.pages().count(PAGE), 2)

    def test_503_is_retried_once_unless_the_site_asks_to_wait(self):
        web = FakeWeb({PAGE: [reply(503), reply(body="ok")]})
        self.assertEqual(web.client().get(PAGE).body, b"ok")
        web = FakeWeb({PAGE: reply(503)})
        self.assertEqual(self.fails(FailureReason.SERVER_ERROR, web.client().get, PAGE).status, 503)
        self.assertEqual(len(web.pages()), 2)
        web = FakeWeb({PAGE: reply(503, retry_after="40")})
        client = web.client()
        self.assertEqual(self.fails(FailureReason.SERVER_ERROR, client.get, PAGE).retry_after, 40)
        self.fails(FailureReason.RATE_LIMITED, client.get, PAGE)
        self.assertEqual(len(web.pages()), 1)

    def test_timeouts_are_retried_once(self):
        slow = FetchError(FailureReason.TIMEOUT)
        self.assertEqual(FakeWeb({PAGE: [slow, reply(body="ok")]}).client().get(PAGE).body, b"ok")
        web = FakeWeb({PAGE: slow})
        self.fails(FailureReason.TIMEOUT, web.client().get, PAGE)
        self.assertEqual(len(web.pages()), 2)

    def test_non_html_is_rejected(self):
        for kind in ("application/pdf", "image/png", "application/json", ""):
            with self.subTest(kind):
                self.fails(FailureReason.NOT_HTML, FakeWeb({PAGE: reply(content_type=kind)}).client().get, PAGE)

    def test_requests_to_one_host_are_spaced(self):
        web = FakeWeb({PAGE: reply(body="ok")})
        client = web.client(host_interval=3)
        client.get(PAGE)
        client.get(PAGE)
        self.assertEqual(web.sleeps, [3, 3])  # robots.txt, page, page

    def test_robots_rules_are_respected(self):
        def allowed(rules, path="/story"):
            web = FakeWeb({"https://news.example/robots.txt": reply(body=rules, content_type="text/plain")})
            return web.client().robots_allow("https://news.example" + path)

        self.assertFalse(allowed("User-agent: *\nDisallow: /"))
        self.assertTrue(allowed("User-agent: *\nDisallow:"))
        self.assertTrue(allowed("User-agent: *\nDisallow: /\nAllow: /story"))
        self.assertFalse(allowed("User-agent: a\nUser-agent: *\nDisallow: /*?print=", "/story?print=1"))
        self.assertTrue(allowed("User-agent: *\nDisallow: /*.pdf$", "/story.pdf.html"))
        self.assertFalse(allowed("User-agent: *\nDisallow: /*.pdf$", "/story.pdf"))
        self.assertTrue(allowed("User-agent: *\nDisallow: /\n\nUser-agent: FactShieldAI\nDisallow: /private"))
        self.assertTrue(allowed("User-agent: OtherBot\nDisallow: /"))
        self.assertEqual(parse_robots(""), [])

    def test_robots_are_checked_after_redirects_and_when_unavailable(self):
        web = FakeWeb({PAGE: reply(302, location="https://closed.example/x"),
                       "https://closed.example/robots.txt": reply(body="User-agent: *\nDisallow: /", content_type="text/plain")})
        self.fails(FailureReason.ROBOTS_DISALLOWED, web.client().get, PAGE)
        self.assertNotIn("https://closed.example/x", web.pages())
        web = FakeWeb({PAGE: reply(body="ok"), "https://news.example/robots.txt": reply(403)})
        self.fails(FailureReason.ROBOTS_DISALLOWED, web.client().get, PAGE)
        self.assertEqual(web.pages(), [])
        web = FakeWeb({PAGE: reply(body="ok"), "https://news.example/robots.txt": reply(500)})
        self.fails(FailureReason.SERVER_ERROR, web.client().get, PAGE)
        self.assertEqual(web.pages(), [])


class TransportTests(Base):
    """Real sockets against a local server. SafeClient itself would refuse this address."""

    @classmethod
    def setUpClass(cls):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                try:
                    getattr(self, "serve_" + self.path.strip("/"))()
                except OSError:
                    pass  # the client is expected to hang up

            def start(self, **headers):
                self.send_response(200)
                for key, value in headers.items():
                    self.send_header(key.replace("_", "-"), value)
                self.end_headers()

            def serve_host(self):
                self.start(Content_Type="text/html")
                self.wfile.write(self.headers["Host"].encode())

            def serve_gzip(self):
                self.start(Content_Encoding="gzip")
                self.wfile.write(gzip.compress("வணக்கம்".encode()))

            def serve_bomb(self):
                self.start(Content_Encoding="gzip")
                self.wfile.write(gzip.compress(b"0" * 20_000_000))

            def serve_declared(self):
                self.start(Content_Length="50000000")

            def serve_endless(self):
                self.start()
                while True:
                    self.wfile.write(b"x" * 65_536)

            def serve_drip(self):
                self.start()
                for _ in range(100):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.05)

            def serve_silent(self):
                time.sleep(1)

            def serve_cut(self):
                self.start(Content_Length="1000")
                self.wfile.write(b"partial")

            def log_message(self, *args):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def fetch(self, path, max_bytes=100_000, **limits):
        url = f"http://name-that-does-not-exist.invalid:{self.server.server_port}/{path}"
        return pinned_transport("GET", url, "127.0.0.1", {}, None, max_bytes, FetchLimits(**limits))

    def test_connects_to_the_checked_address_and_keeps_the_host_name(self):
        self.assertTrue(self.fetch("host").body.startswith(b"name-that-does-not-exist.invalid"))
        self.assertEqual(self.fetch("gzip").body.decode(), "வணக்கம்")

    def test_oversized_pages_are_cut_off(self):
        for path in ("declared", "endless", "bomb"):
            with self.subTest(path):
                self.fails(FailureReason.TOO_LARGE, self.fetch, path)

    def test_slow_servers_time_out(self):
        self.fails(FailureReason.TIMEOUT, self.fetch, "silent", read_timeout=0.1)
        started = time.monotonic()
        self.fails(FailureReason.TIMEOUT, self.fetch, "drip", read_timeout=2, total_timeout=0.3)
        self.assertLess(time.monotonic() - started, 1.5)

    def test_a_cut_off_page_is_not_treated_as_complete(self):
        self.fails(FailureReason.CONNECTION_FAILED, self.fetch, "cut")


class ResolverTests(Base):
    signed = reply(body='<c-wiz><div data-n-a-sg="SIG" data-n-a-ts="1700000000"></div></c-wiz>')

    def answer(self, url):
        rows = [["wrb.fr", "Fbv4je", json.dumps(["garturlres", url]), None, None, None, "generic"]]
        return reply(body=")]}'\n\n" + json.dumps(rows), content_type="application/json")

    def web(self, answer, first=None):
        return FakeWeb({GOOGLE_PAGE: first or self.signed, EXECUTE: answer})

    def test_google_link_becomes_publisher_url_and_is_cached(self):
        web = self.web(self.answer(PAGE))
        resolver = LinkResolver(web.client(), clock=lambda: web.now)
        self.assertEqual(resolver.resolve(GOOGLE_LINK), PAGE)
        self.assertEqual(resolver.resolve(GOOGLE_LINK.replace("rss/", "")), PAGE)
        self.assertEqual([call[0] for call in web.calls], ["GET", "POST"])
        self.assertEqual(web.sleeps, [2])

    def test_older_links_need_no_request(self):
        web = FakeWeb({})
        link = base64.urlsafe_b64encode(b"\x08\x13\x22\x1a" + PAGE.encode() + b"\xd2\x01\x00").decode().rstrip("=")
        self.assertEqual(LinkResolver(web.client()).resolve(f"https://news.google.com/rss/articles/{link}"), PAGE)
        self.assertEqual(web.calls, [])

    def test_direct_links_are_unchanged(self):
        web = FakeWeb({})
        self.assertEqual(LinkResolver(web.client()).resolve(PAGE), PAGE)
        self.assertEqual(web.calls, [])

    def test_redirects(self):
        web = self.web(self.answer("https://unused.example/"), reply(302, location=PAGE))
        self.assertEqual(LinkResolver(web.client()).resolve(GOOGLE_LINK), PAGE)
        for location in ("https://consent.google.com/m?continue=x", "https://www.google.com/sorry/index"):
            with self.subTest(location):
                web = self.web(self.answer(PAGE), reply(302, location=location))
                self.fails(FailureReason.BOT_CHECK, LinkResolver(web.client()).resolve, GOOGLE_LINK)
                self.assertEqual(len(web.calls), 1)

    def test_unusable_answers_are_failures_and_not_cached(self):
        for answer in (reply(body="garbage"), reply(body="[[1]]"), self.answer(None), self.answer("javascript:alert(1)"),
                       self.answer("https://news.google.com/articles/x"), self.answer("http://user@a.example/")):
            with self.subTest(answer.body):
                web = self.web([answer, self.answer(PAGE)])
                resolver = LinkResolver(web.client())
                self.fails(FailureReason.LINK_UNRESOLVED, resolver.resolve, GOOGLE_LINK)
                self.assertEqual(resolver.resolve(GOOGLE_LINK), PAGE)

    def test_unsupported_google_pages(self):
        web = self.web(self.answer(PAGE), reply(body="<html>layout changed</html>"))
        self.fails(FailureReason.LINK_UNRESOLVED, LinkResolver(web.client()).resolve, GOOGLE_LINK)
        self.fails(FailureReason.LINK_UNRESOLVED, LinkResolver(web.client()).resolve, "https://news.google.com/topstories")

    def test_google_429_stops_all_resolving(self):
        web = self.web(self.answer(PAGE), reply(429, retry_after="90"))
        resolver = LinkResolver(web.client())
        self.assertEqual(self.fails(FailureReason.RATE_LIMITED, resolver.resolve, GOOGLE_LINK).retry_after, 90)
        self.fails(FailureReason.RATE_LIMITED, resolver.resolve, GOOGLE_LINK.replace("CBMi", "CBMj"))
        self.assertEqual(len(web.calls), 1)


class ExtractionTests(unittest.TestCase):
    def test_article_text_and_metadata(self):
        head = dated("2026-03-08T18:00:00+05:30") + (
            '<meta name="author" content="Asha Rao"><meta property="og:description" content="Final report">'
            '<link rel="canonical" href="/story">'
        )
        found = extract(page(head=head), PAGE + "?utm_source=x")
        self.assertEqual((found.title, found.publisher, found.author, found.description),
                         ("India win the T20 World Cup", "Example News", "Asha Rao", "Final report"))
        self.assertEqual((found.canonical_url, found.publication_date), (PAGE, "2026-03-08T12:30:00+00:00"))
        for paragraph in ENGLISH:
            self.assertIn(paragraph, found.text.splitlines())
        self.assertNotIn("Cookies", found.text)

    def test_tamil_article(self):
        found = extract(page(TAMIL, title="இந்தியா வெற்றி"), PAGE)
        self.assertEqual(found.title, "இந்தியா வெற்றி")
        for paragraph in TAMIL:
            self.assertIn(paragraph, found.text)

    def test_tamil_author_keeps_its_last_vowel_sign(self):
        # Live pages from BBC Tamil and Hindu Tamil Thisai lost it.
        data = json.dumps({"@type": "NewsArticle", "author": [{"@type": "Person", "name": "பிரதீப் கிருஷ்ணா"}, {"name": "அனலி"}]})
        head = f'<script type="application/ld+json">{data}</script>'
        self.assertEqual(extract(page(TAMIL, head), PAGE).author, "பிரதீப் கிருஷ்ணா; அனலி")

    def test_dates(self):
        future = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        for value, expected in (
            ("2026-03-08T18:00:00Z", "2026-03-08T18:00:00+00:00"), ("2026-03-08 18:00:00 +0530", "2026-03-08T12:30:00+00:00"),
            ("2026-03-08T18:00:00", "2026-03-08"), ("2026-03-08", "2026-03-08"),
            ("Sun, 08 Mar 2026 18:00:00 GMT", "2026-03-08T18:00:00+00:00"),
            ("", None), (None, None), ("yesterday", None), ("2026-13-45", None), ("0001-01-01T00:00:00Z", None),
            ("1970-01-01T00:00:00Z", None), ("1970-01-01", None), ("1969-12-31T19:00:00-05:00", None), (future, None),
        ):
            with self.subTest(value):
                self.assertEqual(parse_page_date(value), expected)

    def test_missing_or_invalid_page_dates_stay_empty(self):
        # The year in the footer and in the text must not be mistaken for a publication date.
        text = ENGLISH + ["Copyright 2019 Example News. Updated 4 May 2019."]
        for head in ("", dated("not a date"), dated("1970-01-01T00:00:00Z")):
            with self.subTest(head):
                self.assertIsNone(extract(page(text, head), PAGE).publication_date)

    def test_json_ld_date_and_paywall(self):
        def script(**fields):
            data = {"@graph": [{"@type": "WebSite", "datePublished": "2001-01-01"}, {"@type": "NewsArticle", **fields}]}
            return f'<script type="application/ld+json">{json.dumps(data)}</script><script type="application/ld+json">{{bad</script>'

        found = extract(page(head=script(datePublished="2026-03-08T10:00:00Z", isAccessibleForFree=True)), PAGE)
        self.assertEqual((found.publication_date, found.paywalled), ("2026-03-08T10:00:00+00:00", False))
        self.assertTrue(extract(page(head=script(isAccessibleForFree="False")), PAGE).paywalled)
        self.assertTrue(extract(page(head=script(hasPart={"isAccessibleForFree": False})), PAGE).paywalled)
        self.assertTrue(extract(page(ENGLISH + ["Subscribe to continue reading this story."]), PAGE).paywalled)
        self.assertFalse(extract(page(["Users must sign in to read messages, the company said."] + ENGLISH * 2), PAGE).paywalled)

    def test_canonical_link_must_stay_on_the_same_site(self):
        for href, expected in (("https://www.news.example/a", "https://www.news.example/a"), ("https://evil.example/a", PAGE),
                               ("https://news.example/", PAGE), ("javascript:x", PAGE)):
            with self.subTest(href):
                found = extract(page(head=f'<link rel="canonical" href="{href}">'), PAGE + "?utm_medium=y&fbclid=1")
                self.assertEqual(found.canonical_url, expected)

    def test_malformed_and_empty_html(self):
        broken = "<html><body><article><h1>India win<p>" + "<p>".join(ENGLISH) + "<div><b></article>"
        self.assertIn(ENGLISH[1], extract(broken, PAGE).text)
        for html in ("", "<html>", "\x00\x01<<<>>>", "plain"):
            with self.subTest(html):
                extract(html, PAGE)

    def test_decoding(self):
        self.assertEqual(decode_html("தமிழ்".encode(), "text/html; charset=iso-8859-1"), "தமிழ்")
        self.assertEqual(decode_html("café".encode("latin-1"), "text/html; charset=latin-1"), "café")
        self.assertEqual(decode_html(b'<meta charset="windows-1252">\x93hi\x94', "text/html"), '<meta charset="windows-1252">“hi”')
        self.assertIn("caf", decode_html(b"caf\xe9", "text/html; charset=nonsense"))


class IngestTests(unittest.TestCase):
    def test_full_article_record(self):
        web = FakeWeb({"https://news.example/a": reply(301, location=PAGE), PAGE: reply(body=page(head=dated("2026-03-08")))})
        before = datetime.now(timezone.utc)
        article = web.ingestor().ingest("https://news.example/a")
        self.assertEqual((article.extraction_status, article.failure_reason), (ExtractionStatus.FULL_ARTICLE, None))
        self.assertEqual((article.original_url, article.final_url, article.canonical_url), ("https://news.example/a", PAGE, PAGE))
        self.assertEqual((article.publication_date, article.extraction_method, len(article.content_hash)), ("2026-03-08", "trafilatura", 64))
        self.assertGreaterEqual(datetime.fromisoformat(article.fetched_at), before)

    def test_missing_date_is_not_replaced_by_the_fetch_time(self):
        article = FakeWeb({PAGE: reply(body=page())}).ingestor().ingest(PAGE)
        self.assertIsNone(article.publication_date)
        self.assertTrue(article.fetched_at)

    def test_full_articles_are_reused_and_failures_are_not(self):
        web = FakeWeb({PAGE: [reply(404), reply(body=page())]})
        ingestor = web.ingestor()
        self.assertEqual(ingestor.ingest(PAGE).failure_reason, FailureReason.NOT_FOUND)
        first = ingestor.ingest(PAGE)
        self.assertEqual(ingestor.ingest(PAGE), first)
        self.assertEqual(len(web.pages()), 2)

    def test_incomplete_articles_never_carry_text(self):
        locked = '<script type="application/ld+json">{"@type":"NewsArticle","isAccessibleForFree":false}</script>'
        for name, answer, headline, status, reason in (
            ("404", reply(404), None, "EXTRACTION_FAILED", "NOT_FOUND"),
            ("404 with feed headline", reply(404), "Feed headline", "HEADLINE_ONLY", "NOT_FOUND"),
            ("403", reply(403), "Feed headline", "ACCESS_RESTRICTED", "ACCESS_DENIED"),
            ("429", reply(429, retry_after="30"), "Feed headline", "HEADLINE_ONLY", "RATE_LIMITED"),
            ("short", reply(body=page(ENGLISH[:1])), None, "HEADLINE_ONLY", "NO_ARTICLE_TEXT"),
            ("paywall", reply(body=page(head=locked)), None, "ACCESS_RESTRICTED", "PAYWALLED"),
            ("bot check", reply(body="<title>Just a moment...</title><p>Checking</p>"), None, "ACCESS_RESTRICTED", "BOT_CHECK"),
            ("pdf", reply(content_type="application/pdf"), "Feed headline", "UNSUPPORTED_FORMAT", "NOT_HTML"),
            ("empty", reply(body=""), None, "EXTRACTION_FAILED", "NO_ARTICLE_TEXT"),
        ):
            with self.subTest(name):
                article = FakeWeb({PAGE: answer}).ingestor().ingest(PAGE, headline=headline)
                self.assertEqual((article.extraction_status.value, article.failure_reason.value), (status, reason))
                self.assertIsNone(article.article_text)
                self.assertIsNone(article.content_hash)

    def test_syndicated_copies_are_linked(self):
        copies = [f"https://site{index}.example/story" for index in range(3)]
        ingestor = FakeWeb({url: reply(body=page()) for url in copies}).ingestor()
        first, second, third = map(ingestor.ingest, copies)
        self.assertIsNone(first.duplicate_of)
        self.assertEqual([second.duplicate_of, third.duplicate_of], [first.article_id] * 2)

    def test_one_failing_site_does_not_affect_another(self):
        web = FakeWeb({"https://down.example/": FetchError(FailureReason.TIMEOUT), PAGE: reply(body=page())})
        ingestor = web.ingestor()
        self.assertEqual(ingestor.ingest("https://down.example/").failure_reason, FailureReason.TIMEOUT)
        self.assertEqual(ingestor.ingest(PAGE).extraction_status, ExtractionStatus.FULL_ARTICLE)

    def test_store_is_bounded_and_expires(self):
        now = [0.0]
        store = EvidenceStore(limits=IngestLimits(max_articles=2, fresh_seconds=5, keep_seconds=10), clock=lambda: now[0])
        for index in range(3):
            now[0] = index / 10
            store.save(Article(article_id=f"a{index}", original_url=f"u{index}", fetched_at="x", article_text="text",
                               content_hash=f"h{index}", extraction_status=ExtractionStatus.FULL_ARTICLE))
        self.assertEqual([bool(store.get(f"a{index}")) for index in range(3)], [False, True, True])
        now[0] = 6
        self.assertIsNone(store.find_full_text("u2"))
        self.assertIsNotNone(store.get("a2"))
        now[0] = 11
        self.assertIsNone(store.get("a2"))

    def test_a_failed_refresh_does_not_erase_the_article(self):
        now = [0.0]
        web = FakeWeb({PAGE: [reply(body=page()), reply(404)]})
        client = web.client()
        ingestor = ArticleIngestor(client, store=EvidenceStore(clock=lambda: now[0]))
        first = ingestor.ingest(PAGE)
        now[0] = 7 * 3600
        self.assertEqual(ingestor.ingest(PAGE).failure_reason, FailureReason.NOT_FOUND)
        self.assertEqual(ingestor.store.get(first.article_id), first)


class ApiTests(unittest.TestCase):
    def client(self, web):
        app = FastAPI()
        app.include_router(router)
        ingestor = web.ingestor()
        app.dependency_overrides[get_ingestor] = lambda: ingestor
        app.dependency_overrides[get_retriever] = lambda: HybridRetriever(ingestor.store)
        return TestClient(app, headers={"X-Workspace-Key": "k" * 32})

    def test_article_and_status(self):
        client = self.client(FakeWeb({PAGE: reply(body=page())}))
        response = client.post("/evidence/v2/articles", json={"url": PAGE})
        data = response.json()
        self.assertEqual((response.status_code, data["extraction_status"]), (200, "FULL_ARTICLE"))
        self.assertNotIn("article_text", data)
        self.assertEqual(data["passages"], 1)
        found = client.post("/evidence/v2/search", json={
            "query": "T20 World Cup final", "article_ids": [data["article_id"]],
        }).json()
        self.assertEqual((found["keyword_search"], found["semantic_search"]), ("OK", "UNAVAILABLE"))
        self.assertEqual(found["results"][0]["chunk"]["canonical_url"], PAGE)
        self.assertEqual(client.post("/evidence/v2/search", json={"query": " "}).status_code, 422)
        # Without naming articles, a search would show what other people have looked up.
        self.assertEqual(client.post("/evidence/v2/search", json={"query": "T20"}).status_code, 422)
        self.assertEqual(len(data["text_preview"]), 300)
        self.assertEqual(client.get(f"/evidence/v2/articles/{data['article_id']}").json(), data)
        self.assertEqual(client.get("/evidence/v2/articles/art_unknown").status_code, 404)

    def test_failures_are_labelled(self):
        response = self.client(FakeWeb({PAGE: reply(429, retry_after="30")})).post("/evidence/v2/articles", json={"url": PAGE})
        data = response.json()
        self.assertEqual((response.status_code, data["failure_reason"], data["retry_after_seconds"]), (200, "RATE_LIMITED", 30))

    def test_unusable_urls_share_one_message(self):
        client = self.client(FakeWeb({}, {"inside.example": ["10.0.0.1"], "gone.example": OSError()}))
        replies = [client.post("/evidence/v2/articles", json={"url": url})
                   for url in ("nonsense", "http://inside.example/", "http://gone.example/")]
        self.assertEqual({(item.status_code, item.text) for item in replies}, {(422, replies[0].text)})
        self.assertEqual(client.post("/evidence/v2/articles", json={"url": ""}).status_code, 422)

    def test_feature_is_off_by_default_and_loads_nothing(self):
        code = (
            "import sys; from app import main; "
            "print(any(r.startswith('/evidence/v2') for r in main.app.openapi()['paths']), "
            "'app.rag.router' in sys.modules, 'trafilatura' in sys.modules)"
        )
        for value, expected in (("", "False False False"), ("true", "True True False")):
            with self.subTest(value):
                run = subprocess.run([sys.executable, "-B", "-c", code], cwd=BACKEND_DIR, capture_output=True, text=True,
                                     env=os.environ | {"FACTSHIELD_RAG_ENABLED": value}, timeout=60)
                self.assertEqual(run.stdout.strip().splitlines()[-1], expected, run.stderr)

    def test_article_ingestion_through_the_real_app(self):
        # A POST to this path once returned 404 because the server ran with the feature off.
        code = """
import json
from fastapi.testclient import TestClient
from app import main
from tests.test_ingestion import PAGE, FakeWeb, page, reply
client = TestClient(main.app, headers={"X-Workspace-Key": "k" * 32})
if main.rag_enabled():
    from app.rag.retriever import HybridRetriever
    from app.rag.router import get_ingestor, get_retriever
    ingestor = FakeWeb({PAGE: reply(body=page())}).ingestor()
    main.app.dependency_overrides[get_ingestor] = lambda: ingestor
    main.app.dependency_overrides[get_retriever] = lambda: HybridRetriever(ingestor.store)
path = "/evidence/v2/articles"
made = client.post(path, json={"url": PAGE})
found = client.get(f"{path}/{made.json().get('article_id')}")
listed = sorted(client.get("/openapi.json").json()["paths"].get(path, {}))
print(json.dumps([made.status_code, made.json().get("extraction_status"), found.status_code, listed]))
"""
        for value, expected in (("true", [200, "FULL_ARTICLE", 200, ["post"]]), ("", [404, None, 404, []])):
            with self.subTest(value):
                run = subprocess.run([sys.executable, "-B", "-c", code], cwd=BACKEND_DIR, capture_output=True, text=True,
                                     env=os.environ | {"FACTSHIELD_RAG_ENABLED": value}, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(json.loads(run.stdout.strip().splitlines()[-1]), expected)


if __name__ == "__main__":
    unittest.main()
