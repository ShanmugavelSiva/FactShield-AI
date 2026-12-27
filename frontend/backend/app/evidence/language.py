"""Can code compare two texts word by word? Only if they share a language.

This recognizes scripts, and English among languages in Latin letters. It does not translate. A
translation made by an AI is not evidence, because nobody has checked it.
"""

from __future__ import annotations

import re
import unicodedata

# A language counts as present if it has at least this share of the letters.
MIN_SHARE = 0.25
_ENGLISH = frozenset(
    "the a an of to in on at by for from with and or but is are was were be been has have had it its this that he she they his her "
    "their as after before not no will would said says who which".split()
)
# Frequent words of other languages in Latin letters, also of Tamil written that way. None of them is English.
_NOT_ENGLISH = frozenset(
    "le les des du une est et dans pour avec qui sur el los las del y en por para con una der das und ist ein eine nicht mit von den "
    "yang dan dengan untuk ini itu oru illa irukku aana enna endru enru intha antha panna pannum vandhu nilavil sendra "
    "hai aur ka ki ke mein nahi".split()
)


def languages(text: object) -> frozenset[str]:
    """The languages with a real share of the text, such as {"tamil"} or {"english", "tamil"}. Empty if unknown."""
    if not isinstance(text, str):
        return frozenset()
    letters: dict[str, int] = {}
    for char in unicodedata.normalize("NFC", text):
        if char.isalpha():
            script = unicodedata.name(char, "UNKNOWN").split()[0].lower()
            letters[script] = letters.get(script, 0) + 1
    total = sum(letters.values())
    found = {script for script, count in letters.items() if count >= MIN_SHARE * total}
    if "latin" in found:
        words = re.findall(r"[^\W\d_]+", text.casefold())
        english, other = (sum(word in known for word in words) for known in (_ENGLISH, _NOT_ENGLISH))
        # Without any typical word, as in a short headline, English is assumed.
        found = found - {"latin"} | {"other latin" if other >= 2 and other > english else "english"}
    return frozenset(found - {"unknown"})


def comparable(text: object, other: object) -> bool:
    return bool(languages(text) & languages(other))
