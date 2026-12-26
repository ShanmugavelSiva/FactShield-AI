"""Checks for text that Gemini writes in its own words.

Quotes are always copied by code. For the sentences around them, code can still make sure that
every number and every quoted phrase comes from the cited evidence. It cannot prove the meaning.
"""

from __future__ import annotations

import re
import unicodedata

from app.evidence.claims import normalize_for_match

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
    """One line of plain text without evidence ids, which are shown as links instead."""
    text = _REFERENCE.sub("", " ".join(str(text or "").split()))
    return re.sub(r"\s+([.,;:])", r"\1", re.sub(r"\s{2,}", " ", text)).strip()[:limit]


def is_grounded(text: str, evidence: list[str]) -> bool:
    """False if the text has a number or a quoted phrase that the evidence does not contain."""
    source = " ".join(evidence)
    if not _numbers(text) <= _numbers(source):
        return False
    flat = normalize_for_match(unicodedata.normalize("NFC", source))
    return all(
        quote.strip(" .,;:!?") in flat
        for quote in _QUOTED.findall(normalize_for_match(unicodedata.normalize("NFC", text)))
    )
