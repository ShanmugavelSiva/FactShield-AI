"""Turn Google News links into publisher URLs.

Google has no documented way to do this. The method below was checked in the M0 test and may
stop working at any time, so callers must be ready to continue with the headline only.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import threading
import time
from collections import OrderedDict
from typing import Callable
from urllib.parse import quote, urlsplit

from app.rag.config import IngestLimits
from app.rag.http_client import FetchError, Response, SafeClient, host_of, normalize_url, redirect_target
from app.rag.models import FailureReason

GOOGLE_NEWS_HOST = "news.google.com"
_ARTICLE_PATH = re.compile(r"/(?:rss/)?(?:articles|read)/([A-Za-z0-9_-]{16,})/?")
_SIGNATURE = re.compile(r'data-n-a-sg="([^"]+)"')
_TIMESTAMP = re.compile(r'data-n-a-ts="(\d+)"')
_EXECUTE_URL = f"https://{GOOGLE_NEWS_HOST}/_/DotsSplashUi/data/batchexecute"


def is_google_news(url: str) -> bool:
    return host_of(url) == GOOGLE_NEWS_HOST


def _is_google(host: str) -> bool:
    return bool(re.search(r"(?:^|\.)google\.[a-z.]{2,6}$", host))


class LinkResolver:
    def __init__(
        self, client: SafeClient, limits: IngestLimits = IngestLimits(),
        clock: Callable[[], float] = time.monotonic,
    ):
        self._client, self._limits, self._clock = client, limits, clock
        self._cache: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._guard = threading.Lock()

    def resolve(self, url: str) -> str:
        """Return the publisher URL. Links from other sites are returned as they are."""
        url = normalize_url(url)
        if not is_google_news(url):
            return url
        match = _ARTICLE_PATH.fullmatch(urlsplit(url).path)
        if not match:
            raise FetchError(FailureReason.LINK_UNRESOLVED)
        article = match.group(1)
        with self._guard:
            cached = self._cache.get(article)
        if cached and cached[0] > self._clock():
            return cached[1]
        resolved = _embedded_url(article) or self._ask_google(article)
        with self._guard:
            self._cache[article] = (self._clock() + self._limits.link_ttl, resolved)
            self._cache.move_to_end(article)
            while len(self._cache) > self._limits.max_links:
                self._cache.popitem(last=False)
        return resolved

    def _send(self, method: str, url: str, **options) -> Response:
        limits = self._client.limits
        return self._client.send(
            method, url, max_bytes=limits.max_google_bytes, interval=limits.google_interval, **options
        )

    def _ask_google(self, article: str) -> str:
        url = f"https://{GOOGLE_NEWS_HOST}/articles/{article}?hl=en-US&gl=US&ceid=US:en"
        for _ in range(3):
            page = self._send("GET", url)
            if page.status == 200:
                break
            url = redirect_target(page)
            host = host_of(url)
            if host != GOOGLE_NEWS_HOST:
                # Some links redirect straight to the publisher. Google's own pages here are
                # consent forms and bot checks, which are never worked around.
                if _is_google(host):
                    raise FetchError(FailureReason.BOT_CHECK, page.status)
                return url
        else:
            raise FetchError(FailureReason.TOO_MANY_REDIRECTS)
        text = page.body.decode("utf-8", "replace")
        signature, timestamp = _SIGNATURE.search(text), _TIMESTAMP.search(text)
        if not signature or not timestamp:
            raise FetchError(FailureReason.LINK_UNRESOLVED)
        context = ["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1,
                   None, None, None, None, None, 0, 1]
        inner = ["garturlreq", [context, "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
                 article, int(timestamp.group(1)), signature.group(1)]
        payload = json.dumps([[["Fbv4je", json.dumps(inner), None, "generic"]]])
        answer = self._send(
            "POST", _EXECUTE_URL, body=("f.req=" + quote(payload)).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
        )
        resolved = _publisher_url(_parse_answer(answer.body.decode("utf-8", "replace")))
        if answer.status != 200 or not resolved:
            raise FetchError(FailureReason.LINK_UNRESOLVED)
        return resolved


def _parse_answer(text: str) -> object:
    for line in text.splitlines():
        if not line.startswith("[["):
            continue
        try:
            for item in json.loads(line):
                if item[0] == "wrb.fr" and item[1] == "Fbv4je":
                    return json.loads(item[2])[1]
        except (ValueError, TypeError, IndexError, KeyError):
            continue
    return None


def _publisher_url(value: object) -> str | None:
    """Accept only a web address outside Google."""
    if not isinstance(value, str):
        return None
    try:
        url = normalize_url(value)
    except FetchError:
        return None
    return None if _is_google(host_of(url)) else url


def _embedded_url(article: str) -> str | None:
    """Older link ids contain the publisher URL itself, so no request is needed."""
    try:
        raw = base64.urlsafe_b64decode(article + "=" * (-len(article) % 4))
    except (binascii.Error, ValueError):
        return None
    match = re.search(rb"https?://[\x21-\x7e]+", raw)
    return _publisher_url(match.group().decode("ascii")) if match else None
