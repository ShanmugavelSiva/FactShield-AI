"""Tests for evaluation/import_articles.py. All articles are invented and every network call fails."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evaluation import import_articles as tool

SUBJECTS = {
    "one": "The river bridge in Sampletown opened to traffic after forty days of repair work on its main arch",
    "two": "Drivers crossed the restored Sampletown crossing on Monday while engineers watched the new supports closely",
    "three": "Officials in the town said that buses would use the rebuilt road over the river from next week onwards",
}


def text(word: str) -> str:
    return "\n".join(f"{SUBJECTS[word]}, part {number} of the {word} report by its own {word} reporter {number}." for number in range(1, 6))


def page(word: str, site: str, publisher: str, extra: str = "") -> str:
    paragraphs = "".join(f"<p>{line}</p>" for line in text(word).splitlines())
    return (
        f'<html><head><title>Bridge {word}</title><link rel="canonical" href="https://{site}/bridge">'
        f'<meta property="og:site_name" content="{publisher}">'
        f'<meta property="article:published_time" content="2026-12-01T08:00:00+00:00">{extra}</head>'
        f"<body><article><h1>Bridge {word}</h1>{paragraphs}</article></body></html>"
    )


class ImportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.saved = self.folder / "saved"
        blocked = patch("socket.socket.connect", side_effect=AssertionError("network used"))
        lookup = patch("socket.getaddrinfo", side_effect=AssertionError("network used"))
        for guard in (blocked, lookup):
            guard.start()
            self.addCleanup(guard.stop)

    def entry(self, name: str, content: str | None = None, **changes) -> dict:
        entry = {
            "url": f"https://www.{name}.example/bridge", "publisher": f"{name.title()} Paper", "title": "Bridge opens",
            "publication_date": "2026-12-01", "file": f"{name}.txt", "complete": True,
        } | changes
        if content is not None:
            (self.folder / entry["file"]).write_text(content, encoding="utf-8")
        return {key: value for key, value in entry.items() if value is not None}

    def run_tool(self, *entries: dict, save: bool = False) -> tuple[int, str]:
        path = self.folder / "list.json"
        path.write_text(json.dumps({"articles": list(entries)}), encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = tool.main([str(path)] + ["--save"] * save, self.saved)
        return code, output.getvalue()

    def three(self) -> list[dict]:
        return [self.entry(name, text(word)) for name, word in (("alpha", "one"), ("beta", "two"), ("gamma", "three"))]

    def test_three_separate_publishers_are_ready(self):
        code, output = self.run_tool(*self.three())
        self.assertEqual(code, 0, output)
        self.assertIn("3 of 3", output)
        self.assertIn("needs its own approval", output)
        self.assertFalse(self.saved.exists(), "a check must not write anything")

    def test_saving_keeps_every_fact_and_never_overwrites(self):
        entries = self.three()
        self.run_tool(*entries, save=True)
        first = {path: path.read_bytes() for path in self.saved.rglob("*.json")}
        self.run_tool(*entries, save=True)
        self.assertEqual(len(list(self.saved.iterdir())), 2)
        self.assertEqual({path: path.read_bytes() for path in first}, first)
        folder = next(iter(first)).parent
        article = json.loads((folder / "articles.json").read_text(encoding="utf-8"))[0]
        self.assertEqual(article["article_text"], text("one"))
        self.assertEqual(article["content_hash"], hashlib.sha256(text("one").encode()).hexdigest())
        self.assertEqual(
            (article["publisher"], article["canonical_url"], article["extraction_status"], article["publication_date"]),
            ("Alpha Paper", "https://www.alpha.example/bridge", "FULL_ARTICLE", "2026-12-01"),
        )
        self.assertEqual(json.loads((folder / "check.json").read_text(encoding="utf-8"))["opened_web_addresses"], 0)

    def test_copies_editions_and_one_site_do_not_count_twice(self):
        first, second, third = self.three()
        cases = {
            "near copy": self.entry("delta", text("one") + "\nOne more line from the agency desk."),
            "same page": self.entry("alpha", text("two"), publisher="Another Name", file="again.txt"),
            "same site": self.entry("news.alpha", text("two"), publisher="Another Name", file="site.txt"),
            "same publisher": self.entry("omega", text("two"), publisher="Alpha Paper Tamil"),
        }
        for name, other in cases.items():
            with self.subTest(name):
                code, output = self.run_tool(first, other, third)
                self.assertEqual(code, 1, output)
                self.assertIn("2 of 3", output)

    def test_only_complete_articles_count(self):
        first, second, _ = self.three()
        cases = {
            "address only": self.entry("delta", file=None),
            "not confirmed": self.entry("delta", text("three"), complete=False, file="unconfirmed.txt"),
            "too short": self.entry("delta", "Bridge opens.", file="short.txt"),
            "missing file": self.entry("delta", file="missing.txt"),
            "paywall": self.entry("delta", file="d.html"),
        }
        (self.folder / "d.html").write_text(page("three", "www.delta.example", "Delta Paper").replace(
            "</article>", "<p>Subscribe to continue reading this story.</p></article>"), encoding="utf-8")
        for name, other in cases.items():
            with self.subTest(name):
                code, output = self.run_tool(first, second, other)
                self.assertEqual(code, 1, output)
                self.assertIn("2 of 3", output)

    def test_a_saved_page_is_read_like_a_fetched_one(self):
        (self.folder / "p.html").write_text(page("one", "www.alpha.example", "Alpha Paper"), encoding="utf-8")
        article, notes = tool.read_entry(self.entry("alpha", file="p.html", publication_date="2026-11-30"), self.folder)
        self.assertEqual(article.extraction_status.value, "FULL_ARTICLE")
        self.assertTrue(article.publication_date.startswith("2026-12-01"))
        self.assertIn("another date", " ".join(notes))
        self.assertNotIn("names its publisher", " ".join(notes))

    def test_a_page_of_another_site_is_refused(self):
        (self.folder / "p.html").write_text(page("one", "www.other.example", "Other"), encoding="utf-8")
        article, notes = tool.read_entry(self.entry("alpha", file="p.html"), self.folder)
        self.assertIsNone(article.article_text)
        self.assertIn("another site", " ".join(notes))

    def test_a_missing_or_impossible_date_is_never_invented(self):
        for date in (None, "1970-01-01", "2999-01-01", "yesterday"):
            with self.subTest(date):
                article, notes = tool.read_entry(self.entry("alpha", text("one"), publication_date=date), self.folder)
                self.assertIsNone(article.publication_date)
                self.assertIn("no publication date", notes)

    def test_files_outside_the_folder_and_bad_addresses_are_refused(self):
        inside = self.folder / "inside"
        inside.mkdir()
        (self.folder / "secret.txt").write_text(text("one"), encoding="utf-8")
        for name in ("../secret.txt", str(self.folder / "secret.txt"), "list.json"):
            with self.subTest(name):
                self.assertIsNone(tool.read_entry(self.entry("alpha", file=name), inside)[0].article_text)
        for url in ("file:///etc/passwd", "https://user:pw@alpha.example/", "javascript:alert(1)"):
            with self.subTest(url):
                self.assertIsNone(tool.read_entry(self.entry("alpha", text("one"), url=url), self.folder)[0].article_text)

    def test_a_damaged_list_is_explained(self):
        path = self.folder / "bad.json"
        for content in ("{", "[]", '{"articles": []}', '{"articles": [{"url": "https://a.example/"}]}',
                        '{"articles": [{"url": "https://a.example/", "publisher": "A", "api_key": "x"}]}',
                        '{"articles": [{"url": 5, "publisher": "A"}]}'):
            with self.subTest(content), contextlib.redirect_stdout(io.StringIO()):
                path.write_text(content, encoding="utf-8")
                self.assertEqual(tool.main([str(path)], self.saved), 2)

    def test_tamil_text_is_kept_as_it_is(self):
        tamil = "\n".join(f"ஆற்றுப் பாலம் {number} நாட்களுக்குப் பிறகு போக்குவரத்துக்குத் திறக்கப்பட்டது என்று அதிகாரிகள் தெரிவித்தனர்." for number in range(10, 20))
        article, _ = tool.read_entry(self.entry("alpha", tamil), self.folder)
        self.assertEqual(article.article_text, tamil)


if __name__ == "__main__":
    unittest.main()
