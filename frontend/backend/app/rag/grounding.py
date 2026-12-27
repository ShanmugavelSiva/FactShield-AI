"""Checks for text that Gemini writes in its own words.

Quotes are always copied by code. For the sentences around them, code can still make sure that
every number and every quoted phrase comes from the cited evidence. It cannot prove the meaning.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

from app.evidence.claims import normalize_for_match, split_sentences
from app.evidence.invented import invents_a_source

_REFERENCE = re.compile(r"[\[(](?:\s*[SCAB]\d*(?:-\d+)?\s*[,;]?)+[\])]|\bS\d+-\d+\b")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_QUOTED = re.compile(r'"([^"]{3,})"')


def _numbers(text: str) -> set[str]:
    found: set[str] = set()
    for number in _NUMBER.findall(unicodedata.normalize("NFKC", text)):
        number = number.replace(",", "")
        # 08.03.2026 is a date, 7.9 is one number.
        parts = number.split(".") if number.count(".") > 1 else [number]
        found |= {part.lstrip("0") or "0" for part in parts}
    return found


def tidy(text: object, limit: int = 600) -> str:
    """One line of plain text without evidence ids, which are shown as links instead.

    A text that is too long ends after a whole sentence, because half of one can say the opposite.
    """
    text = _REFERENCE.sub("", " ".join(text.split())) if isinstance(text, str) else ""
    text = re.sub(r"\s+([.,;:])", r"\1", re.sub(r"\s{2,}", " ", text)).strip()
    if len(text) <= limit:
        return text
    kept = ""
    for sentence in split_sentences(text):
        if len(kept) + len(sentence) >= limit:
            break
        kept = f"{kept} {sentence}".strip()
    return kept


def without_quoted_claim(text: str, claims: list[str]) -> str:
    """Leave out quotations of the submitted claims. Quoting a claim does not state that it is true."""
    flat = [normalize_for_match(unicodedata.normalize("NFC", claim)) for claim in claims]

    def keep(match: re.Match) -> str:
        quote = normalize_for_match(unicodedata.normalize("NFC", match[1])).strip(" .,;:!?")
        return "" if quote and any(quote in claim for claim in flat) else match[0]

    return re.sub(r'["“”]([^"“”]{3,})["“”]', keep, text)


# T20, 5G and COVID-19 are names, not figures.
_NAME = re.compile(r"\b(?:[A-Za-z]+-?\d+[A-Za-z]*|\d+[A-Za-z]+)\b")


def only_names(text: str) -> str:
    return " ".join(_NAME.findall(text))


def is_grounded(text: str, evidence: list[str], names: Iterable[str | None] = ()) -> bool:
    """False if the text has a number, a quoted phrase, a link or a news organization that is not in the evidence.

    `names` are the publishers and links that the text may mention besides.
    """
    if invents_a_source(text, [*evidence, *filter(None, names)]):
        return False
    source = " ".join(evidence)
    if not _numbers(text) <= _numbers(source):
        return False
    flat = normalize_for_match(unicodedata.normalize("NFC", source))
    return all(
        quote.strip(" .,;:!?") in flat
        for quote in _QUOTED.findall(normalize_for_match(unicodedata.normalize("NFC", text)))
    )
