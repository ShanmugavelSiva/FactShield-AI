"""Extract article text and metadata from a publisher page."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterator
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from app.evidence.service import parse_published_at
from app.rag.http_client import FetchError, host_of, normalize_url

METHOD = "trafilatura"
_ARTICLE_TYPES = re.compile(r"(?:Article|BlogPosting|Report)$")
_DATE_FIELDS = {
    "article:published_time", "og:published_time", "og:article:published_time", "datepublished",
    "publish-date", "publishdate", "publish_date", "pubdate", "parsely-pub-date", "dc.date.issued",
}
_TRACKING = re.compile(r"utm_\w+|gclid|fbclid|ocid|cmpid", re.IGNORECASE)
_BOT_CHECK = re.compile(
    r"just a moment|attention required|are you (?:a )?(?:human|robot)|verify (?:that )?you are (?:a )?human"
    r"|access denied|captcha|unusual traffic|pardon our interruption", re.IGNORECASE,
)
_CUT_OFF = re.compile(
    r"(?:subscribe|sign in|log in|register)[^.\n]{0,60}(?:to (?:continue|keep|read)|for full access)"
    r"|(?:already a subscriber|this (?:article|story|content) is (?:only )?(?:for|available to) (?:\w+ )?subscribers)",
    re.IGNORECASE,
)


@dataclass
class Extracted:
    title: str | None = None
    text: str | None = None
    publisher: str | None = None
    canonical_url: str | None = None
    publication_date: str | None = None
    author: str | None = None
    description: str | None = None
    paywalled: bool = False
    bot_check: bool = False


def decode_html(body: bytes, content_type: str) -> str:
    """Decode a page, preferring UTF-8 because declared charsets are often wrong."""
    try:
        return body.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    declared = re.search(r"charset=[\"']?([\w-]+)", content_type, re.IGNORECASE) or re.search(
        rb"charset=[\"']?([\w-]+)", body[:4096], re.IGNORECASE
    )
    name = declared.group(1) if declared else "windows-1252"
    try:
        return body.decode(name.decode("ascii") if isinstance(name, bytes) else name, "replace")
    except (LookupError, UnicodeError):
        return body.decode("utf-8", "replace")


def parse_page_date(value: object) -> str | None:
    """Return ISO 8601, or None. Without a time zone only the date is certain, so keep only that."""
    text = str(value or "").strip()
    if not re.match(r"\d{4}-\d\d-\d\d", text):
        return parse_published_at(text)
    try:
        parsed = datetime.fromisoformat(re.sub(r"\s+(?=[+-]\d\d:?\d\d$)", "", text))
    except ValueError:
        return None
    moment = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    try:
        moment = moment.astimezone(timezone.utc)
    except OverflowError:
        return None
    now = datetime.now(timezone.utc)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    if moment.year < 1800 or moment > now + timedelta(days=1) or abs(moment - epoch) <= timedelta(days=1):
        return None
    return moment.isoformat() if parsed.tzinfo else parsed.date().isoformat()


def _json_ld(soup: BeautifulSoup) -> Iterator[dict]:
    for script in soup.find_all("script", type=re.compile(r"ld\+json", re.IGNORECASE)):
        try:
            queue = [json.loads(script.string or "", strict=False)]
        except (ValueError, RecursionError):
            continue
        seen = 0
        while queue and seen < 500:
            seen += 1
            item = queue.pop(0)
            if isinstance(item, list):
                queue.extend(item)
            elif isinstance(item, dict):
                queue.extend(value for key, value in item.items() if key in {"@graph", "mainEntity", "hasPart"})
                yield item


def _is_article(item: dict) -> bool:
    types = item.get("@type")
    return any(_ARTICLE_TYPES.search(str(kind)) for kind in (types if isinstance(types, list) else [types]))


def _author(items: list[dict], soup: BeautifulSoup) -> str | None:
    """Prefer the names the page declares: Trafilatura drops the last vowel sign of Tamil names."""
    names: list[str] = []
    for item in filter(_is_article, items):
        authors = item.get("author")
        for author in authors if isinstance(authors, list) else [authors]:
            name = _clean(author.get("name") if isinstance(author, dict) else author, 100)
            if name and not name.startswith("http") and name not in names:
                names.append(name)
    if names:
        return "; ".join(names[:5])
    tag = soup.find("meta", attrs={"name": re.compile(r"^author$", re.IGNORECASE)}, content=True)
    return _clean(tag["content"], 300) if tag else None


def _same_site(left: str, right: str) -> bool:
    left, right = (re.sub(r"^(?:www|m|amp)\.", "", host) for host in (left, right))
    return left == right or left.endswith("." + right) or right.endswith("." + left)


def _canonical(soup: BeautifulSoup, page_url: str) -> str:
    """Use the page's canonical link, but only within its own site."""
    link = soup.find("link", rel="canonical", href=True)
    if link:
        try:
            url = normalize_url(urljoin(page_url, link["href"].strip()))
            # Some sites point every page at their home page.
            if _same_site(host_of(url), host_of(page_url)) and urlsplit(url).path != "/":
                return url
        except (FetchError, ValueError):
            pass
    parts = urlsplit(page_url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.fullmatch(key)]
    return parts._replace(query=urlencode(query), fragment="").geturl()


def _clean(value: object, limit: int) -> str | None:
    text = " ".join(unicodedata.normalize("NFC", str(value or "")).split())
    return text[:limit] or None


def extract(html: str, page_url: str) -> Extracted:
    # Imported on first use, so the API uses no extra memory while the feature is off.
    import trafilatura

    soup = BeautifulSoup(html, "html.parser")
    items = list(_json_ld(soup))
    dates = [item.get("datePublished") for item in items if _is_article(item)]
    for tag in soup.find_all(["meta", "time"]):
        names = {str(tag.get(name) or "").lower() for name in ("property", "name", "itemprop")}
        if names & _DATE_FIELDS:
            dates.append(tag.get("content") or tag.get("datetime"))
    result = Extracted(
        canonical_url=_canonical(soup, page_url),
        publication_date=next(filter(None, map(parse_page_date, dates)), None),
        paywalled=any(str(item.get("isAccessibleForFree")).lower() == "false" for item in items),
    )
    page_title = _clean(soup.title.get_text(" ") if soup.title else "", 500)
    try:
        found = trafilatura.bare_extraction(
            html, url=page_url, with_metadata=True, include_comments=False, include_tables=False
        )
    except Exception as error:  # a broken page must not stop the other articles
        print(f"Article extraction failed: {type(error).__name__}")
        found = None
    data = found.as_dict() if found is not None else {}
    result.title = _clean(data.get("title"), 500) or page_title
    result.publisher = _clean(data.get("sitename"), 200)
    result.author = _author(items, soup) or _clean(data.get("author"), 300)
    result.description = _clean(data.get("description"), 1000)
    lines = (_clean(line, 100_000) for line in str(data.get("text") or "").splitlines())
    result.text = "\n".join(filter(None, lines)) or None
    text = result.text or ""
    result.paywalled = result.paywalled or bool(_CUT_OFF.search(text[-400:]))
    # Bot checks are short pages, so a real article about CAPTCHAs is not affected.
    result.bot_check = len(text) < 1000 and bool(_BOT_CHECK.search(page_title or ""))
    return result
