"""Links and news organizations that a text written by Gemini names without having them from the sources.

Only well-known organizations are recognized. An unknown invented name is not noticed, and neither
is a true name with an invented statement.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

_LINK = re.compile(
    r"(?:https?://|www\.)[^\s\"'<>()\[\]]+|(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:com|org|net|info|news|gov|edu|int|example|io|co|in|uk|lk)\b(?:/[^\s\"'<>()\[\]]*)?"
)
# Different names of one organization stand together. Names that are also ordinary words are left out.
_OUTLETS = [
    (re.compile("|".join(rf"(?<!\w){name}" + (r"(?!\w)" if name.isascii() else "") for name in names)), names)
    for names in (
        ("Reuters", "ராய்ட்டர்ஸ்"), ("Associated Press",), ("AFP", "Agence France-Presse"), ("BBC", "பிபிசி"), ("CNN", "சிஎன்என்"),
        ("PTI", "Press Trust of India", "பிடிஐ"), ("ANI",), ("NDTV",), ("Al Jazeera", "அல் ஜசீரா"), ("Bloomberg",),
        ("New York Times",), ("Washington Post",), ("Wall Street Journal",), ("Times of India",), ("Hindustan Times",),
        ("Indian Express",), ("India Today",), ("Deccan Herald",), ("Daily Thanthi", "தினத்தந்தி"), ("Dinamalar", "தினமலர்"),
        ("Dinamani", "தினமணி"), ("Snopes",), ("PolitiFact",), ("FactCheck.org",), ("Alt News",), ("AltNews",),
    )
]


def links(text: str) -> set[str]:
    return {link.rstrip(".,;:!?…।").rstrip("/") for link in _LINK.findall(text)}


def invents_a_source(text: str, known: Iterable[str]) -> bool:
    """True if the text has a link or names a known news organization that `known` does not contain."""
    text = unicodedata.normalize("NFC", text)
    known = unicodedata.normalize("NFC", "\n".join(known))
    allowed = links(known)
    for link in links(text):
        # A bare site name may stand for one of the links. A complete link must be one of them.
        bare = "/" not in link.removeprefix("https://").removeprefix("http://")
        site = link.removeprefix("https://").removeprefix("http://").removeprefix("www.")
        if link not in allowed and not (bare and any(re.search(rf"(?:^|[/.]){re.escape(site)}(?:/|$)", item) for item in allowed)):
            return True
    flat = known.casefold()
    return any(pattern.search(text) and not any(name.casefold() in flat for name in names) for pattern, names in _OUTLETS)
