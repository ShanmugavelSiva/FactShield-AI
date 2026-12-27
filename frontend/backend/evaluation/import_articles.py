"""Read articles that a person saved by hand, and check whether they come from separate publishers.

This tool never opens a web address and never asks Gemini. It reads a list and the files next to it:

    {"articles": [{
        "url": "https://www.example.org/news/bridge",   the address the article was saved from
        "publisher": "Example News",
        "title": "Bridge opens",                        optional for .html
        "publication_date": "2026-12-01",               optional, never guessed
        "file": "example.html",                         .html, .htm or .txt; leave out if there is only an address
        "complete": true                                you compared the file with the page: nothing is missing
    }]}

    venv/bin/python evaluation/import_articles.py LIST.json           # check only, writes nothing
    venv/bin/python evaluation/import_articles.py LIST.json --save    # also saves them in a new folder

Saved articles go to a new folder in app/data/rag/article_imports, which Git ignores. They do not enter
the evidence database and no saved evaluation is changed. The result says whether three separate
publishers are there, not whether they support a claim: that still needs an approved live run.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from bs4 import BeautifulSoup

from app.rag.config import FetchLimits, IngestLimits, data_dir
from app.rag.extractor import METHOD, Extracted, decode_html, extract, parse_page_date
from app.rag.http_client import FetchError, normalize_url
from app.rag.ingest import _article_id, _incomplete
from app.rag.models import Article, CitedEvidence, EvidenceKind, ExtractionStatus, FailureReason, PublisherCheck, SourceReport
from app.rag.ranking import check_publishers, is_near_copy, publisher_key, site_of

MAX_ARTICLES = 20
FIELDS = {"url", "publisher", "title", "publication_date", "file", "complete"}


class ListError(ValueError):
    """The list cannot be used at all."""


def _read_list(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise ListError(f"The list cannot be read: {type(error).__name__}") from error
    entries = data.get("articles") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries or len(entries) > MAX_ARTICLES:
        raise ListError(f'The list needs "articles" with 1 to {MAX_ARTICLES} entries')
    for number, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or set(entry) - FIELDS:
            raise ListError(f"Entry {number} may only have: {', '.join(sorted(FIELDS))}")
        if not all(isinstance(entry.get(name) or "", str) for name in FIELDS - {"complete"}):
            raise ListError(f"Entry {number}: every field except complete must be text")
        if not (entry.get("url") or "").strip() or not (entry.get("publisher") or "").strip():
            raise ListError(f"Entry {number} needs a url and a publisher")
    return entries


def _read_file(folder: Path, name: str) -> tuple[bytes | None, str | None]:
    path = (folder / name).resolve()
    if not path.is_relative_to(folder.resolve()) or path.suffix.lower() not in {".html", ".htm", ".txt"}:
        return None, "the file must be .html, .htm or .txt and lie in the folder of the list"
    if not path.is_file():
        return None, "the file does not exist"
    if path.stat().st_size > FetchLimits().max_page_bytes:
        return None, "the file is too large"
    return path.read_bytes(), None


def _declared_sites(html: str) -> set[str]:
    """The sites a saved page says it belongs to."""
    soup = BeautifulSoup(html, "html.parser")
    links = [tag.get("href") for tag in soup.find_all("link", rel="canonical")]
    links += [tag.get("content") for tag in soup.find_all("meta", property="og:url")]
    return {site_of(link) for link in links if re.match(r"https?://", str(link or ""))}


def read_entry(entry: dict, folder: Path) -> tuple[Article, list[str]]:
    """One article as the app would store it, and what a person should look at."""
    notes: list[str] = []
    publisher, title = entry["publisher"].strip(), (entry.get("title") or "").strip() or None
    record = {"original_url": entry["url"].strip(), "publisher": publisher, "title": title, "fetched_at": datetime.now(timezone.utc).isoformat()}
    try:
        url = normalize_url(entry["url"])
    except FetchError as error:
        return _incomplete(record, error.reason), ["the address cannot be used"]
    stated = parse_page_date(entry.get("publication_date") or "")
    if entry.get("publication_date") and not stated:
        notes.append("the date in the list is not a possible date and was left out")
    record |= {"canonical_url": url, "publication_date": stated}
    if not entry.get("file"):
        return _incomplete(record, FailureReason.NO_ARTICLE_TEXT), notes + ["only an address: nothing was read or opened"]
    body, problem = _read_file(folder, entry["file"])
    if body is None:
        return _incomplete(record, FailureReason.NO_ARTICLE_TEXT), notes + [problem]

    if entry["file"].lower().endswith(".txt"):
        try:
            text = unicodedata.normalize("NFC", body.decode("utf-8-sig"))
        except UnicodeDecodeError:
            return _incomplete(record, FailureReason.NO_ARTICLE_TEXT), notes + ["the text file is not UTF-8"]
        lines = (" ".join(line.split()) for line in text.splitlines())
        found, method = Extracted(text="\n".join(filter(None, lines)) or None), "text file"
        notes.append("a text file: publisher, address and date are only what the list says")
    else:
        html = decode_html(body, "")
        if _declared_sites(html) - {site_of(url)}:
            # Otherwise one publisher's page could be counted under another one's address.
            return _incomplete(record, FailureReason.NO_ARTICLE_TEXT), notes + ["the page says that it belongs to another site"]
        found, method = extract(html, url), METHOD
        record["canonical_url"] = found.canonical_url or url
        if found.publisher and publisher_key(found.publisher) != publisher_key(publisher):
            notes.append(f"the page names its publisher as {found.publisher!r}")
        if found.publication_date and stated and found.publication_date[:10] != stated[:10]:
            notes.append("the page states another date than the list, and the page's date is used")
        record |= {
            "title": found.title or title, "author": found.author, "description": found.description,
            "publication_date": found.publication_date or stated,
        }
    if not record["publication_date"]:
        notes.append("no publication date")
    if found.bot_check or found.paywalled:
        return _incomplete(record, FailureReason.BOT_CHECK if found.bot_check else FailureReason.PAYWALLED), notes
    if len(found.text or "") < IngestLimits().min_article_chars:
        return _incomplete(record, FailureReason.NO_ARTICLE_TEXT), notes + ["too little article text"]
    if entry.get("complete") is not True:
        return _incomplete(record, FailureReason.NO_ARTICLE_TEXT), notes + ['not confirmed as complete ("complete": true)']
    return Article(
        **record, article_id=_article_id(record["canonical_url"]), article_text=found.text,
        extraction_status=ExtractionStatus.FULL_ARTICLE, extraction_method=f"manual import, {method}",
        content_hash=hashlib.sha256(found.text.encode()).hexdigest(),
    ), notes


def find_copies(articles: list[Article]) -> dict[int, int]:
    """Position of each article that repeats an earlier one, and the position of that one."""
    copies: dict[int, int] = {}
    for later, article in enumerate(articles):
        for earlier, other in enumerate(articles[:later]):
            same_page = article.article_id == other.article_id
            same_text = article.article_text and other.article_text and (
                article.content_hash == other.content_hash or is_near_copy(article.article_text, other.article_text)
            )
            if same_page or same_text:
                copies[later] = copies.get(earlier, earlier)
                break
    return copies


def count_publishers(articles: list[Article], copies: dict[int, int]) -> PublisherCheck:
    """The app's own rule, as if every full article had a sentence that settles the claim."""
    sources = {
        f"S{number}": SourceReport(
            source_id=f"S{number}", article_id=article.article_id, publisher=article.publisher,
            url=article.canonical_url or article.original_url, extraction_status=article.extraction_status,
            content_hash=article.content_hash, same_text_as=f"S{copies[number]}" if number in copies else None,
        ) for number, article in enumerate(articles)
    }
    cited = [
        CitedEvidence(
            source_id=key, evidence_id=key, quote="", stance="supports", url=source.url,
            kind=EvidenceKind.ARTICLE_SENTENCE if source.content_hash else EvidenceKind.HEADLINE,
        ) for key, source in sources.items()
    ]
    return check_publishers(cited, sources)


def save(articles: list[Article], summary: dict, parent: Path) -> Path:
    """Write into a new folder. An existing one is never touched."""
    folder = parent / f"import-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}"
    folder.mkdir(parents=True, exist_ok=False)
    for name, data in (("articles.json", [article.model_dump(mode="json") for article in articles]), ("check.json", summary)):
        with (folder / name).open("x", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
    return folder


def main(arguments: list[str], parent: Path | None = None) -> int:
    wanted = [argument for argument in arguments if argument != "--save"]
    if len(wanted) != 1 or wanted[0].startswith("-"):
        print("Use: import_articles.py LIST.json [--save]")
        return 2
    path = Path(wanted[0])
    try:
        entries = _read_list(path)
    except ListError as error:
        print(error)
        return 2
    read = [read_entry(entry, path.parent) for entry in entries]
    articles = [article for article, _ in read]
    copies = find_copies(articles)
    articles = [
        article.model_copy(update={"duplicate_of": articles[copies[number]].article_id}) if number in copies else article
        for number, article in enumerate(articles)
    ]
    check = count_publishers(articles, copies)
    for number, (article, notes) in enumerate(zip(articles, (notes for _, notes in read)), 1):
        print(f"\n{number}. {article.publisher}: {article.title or 'no title'}")
        print(f"   {article.canonical_url or article.original_url}")
        print(f"   {article.extraction_status.value}, date {article.publication_date or 'unknown'}, {len(article.article_text or '')} characters")
        if article.article_text:
            lines = article.article_text.splitlines()
            print(f"   content hash {article.content_hash}\n   begins: {lines[0][:90]}\n   ends:   {lines[-1][-90:]}")
        if number - 1 in copies:
            notes = notes + [f"repeats number {copies[number - 1] + 1} and is not counted again"]
        for note in notes:
            print(f"   - {note}")
    print(f"\nSeparate publishers with a full article: {len(check.full_articles)} of {check.required} needed ({', '.join(check.full_articles) or 'none'})")
    print("READY for a live check, which needs its own approval." if check.passed else "NOT READY.")
    print("Compare beginning and end with the original pages. Names, dates and completeness rest on your list.")
    if "--save" in arguments:
        summary = {
            "publisher_check": check.model_dump(), "opened_web_addresses": 0, "asked_gemini": False,
            "notes": [notes for _, notes in read],
        }
        print(f"Saved in {save(articles, summary, parent or data_dir() / 'article_imports')}")
    else:
        print("Nothing was saved. Add --save to keep the result.")
    return 0 if check.passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
