"""Shared text normalization for candidate training and FastAPI inference."""

from __future__ import annotations

import re
import unicodedata


_URL_PATTERN = re.compile(r"(?:https?://|www\.)\S+", flags=re.IGNORECASE)
_DISALLOWED_PATTERN = re.compile(r"[^a-z0-9\s.,!?;:'\"()/%$#@+&=\-]")
_WHITESPACE_PATTERN = re.compile(r"\s+")
_PUNCTUATION_TRANSLATION = str.maketrans({
    "‘": "'",
    "’": "'",
    "‛": "'",
    "“": '"',
    "”": '"',
    "„": '"',
    "–": "-",
    "—": "-",
    "−": "-",
})


def clean_text(value: object) -> str:
    """Normalize article text consistently while preserving useful signals.

    Keeps digits and common sentence/measurement punctuation, removes URLs,
    normalizes Unicode and whitespace, and expands negative contractions so
    negation remains explicit for the word TF-IDF model.
    """
    text = "" if value is None else str(value)
    text = unicodedata.normalize("NFKC", text).lower().translate(_PUNCTUATION_TRANSLATION)
    text = _URL_PATTERN.sub(" ", text)

    # Handle irregular forms before the general n't rule.
    text = re.sub(r"\bcan't\b", "can not", text)
    text = re.sub(r"\bwon't\b", "will not", text)
    text = re.sub(r"\bshan't\b", "shall not", text)
    text = re.sub(r"n't\b", " not", text)

    text = _DISALLOWED_PATTERN.sub(" ", text)
    return _WHITESPACE_PATTERN.sub(" ", text).strip()
