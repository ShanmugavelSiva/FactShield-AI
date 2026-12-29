"""Compare the figures and the time in a claim with the quoted evidence.

Gemini proposes which sentences support a claim. Code cannot judge their meaning, but it can see
that a sentence without the claimed figure, or one printed before the event, does not prove it.
"""

from __future__ import annotations

import re
import unicodedata

from app.rag.timeline import MONTHS

_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
# English month names need a capital, because "may" and "march" are also verbs. Tamil names lose
# their last mark when a suffix follows: டிசம்பர், டிசம்பரில்.
_FULL_NAMES = {
    (name.capitalize() if name.isascii() else name.removesuffix("்")): number
    for name, number in MONTHS.items() if not name.isascii() or len(name) > 4 or name in {"may", "june", "july"}
}
_MONTH = "|".join(sorted(_FULL_NAMES, key=len, reverse=True))
# "மே" is also how words such as மேலும் begin.
_MONTH = _MONTH.replace("மே", "மே(?![\u0b80-\u0bff])")
_MONTH_NAME = re.compile(rf"(?<!\w)(?:{_MONTH})(?:(?!\w)|(?<=[\u0b80-\u0bff]))")
_DATE = re.compile(
    rf"(?<!\d)\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{_MONTH})|(?:{_MONTH})[்]?\s+\d{{1,2}}(?:st|nd|rd|th)?(?!\d)"
    r"|(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)|(?<!\d)\d{1,2}[/.]\d{1,2}[/.]\d{4}(?!\d)"
)
# T20, 5G, COVID-19, சந்திரயான்-3 and Apollo 11 are names, not figures.
_NAME = re.compile(r"[A-Za-z\u0b80-\u0bff]-?\d+[A-Za-z]*|\d+[A-Za-z]+|\b[A-Z][A-Za-z]+ \d+(?![\d.,]*\d)")
_SCALES = {
    "hundred": 1e2, "thousand": 1e3, "lakh": 1e5, "lakhs": 1e5, "million": 1e6, "mn": 1e6, "crore": 1e7, "crores": 1e7,
    "billion": 1e9, "bn": 1e9, "trillion": 1e12, "ஆயிர": 1e3, "லட்ச": 1e5, "இலட்ச": 1e5, "கோடி": 1e7,
}
_FIGURE = re.compile(
    rf"(\d+(?:[.,:]\d+)*)(?:[\s-]*({'|'.join(sorted(_SCALES, key=len, reverse=True))})(?![a-z]))?", re.IGNORECASE
)
_WORDS = {
    word: number for number, words in {
        1: "one", 2: "two இரண்டு", 3: "three மூன்று", 4: "four நான்கு", 5: "five ஐந்து", 6: "six ஆறு", 7: "seven ஏழு",
        8: "eight எட்டு", 9: "nine ஒன்பது", 10: "ten பத்து", 11: "eleven பதினொன்று", 12: "twelve dozen பன்னிரண்டு", 13: "thirteen பதின்மூன்று", 14: "fourteen பதினான்கு",
        15: "fifteen பதினைந்து", 16: "sixteen பதினாறு", 17: "seventeen பதினேழு", 18: "eighteen பதினெட்டு", 19: "nineteen பத்தொன்பது",
        20: "twenty இருபது", 30: "thirty முப்பது",
        40: "forty நாற்பது", 50: "fifty ஐம்பது", 60: "sixty அறுபது", 70: "seventy எழுபது", 80: "eighty எண்பது", 90: "ninety தொண்ணூறு",
        100: "hundred நூறு", 1000: "thousand ஆயிரம்",
    }.items() for word in words.split()
}


# "ஆக.5" and "ஆகஸ்டு 5" are the fifth of August.
_SHORT_MONTH = re.compile(r"(?<![\u0b80-\u0bff])(ஜன|பிப்|மார்|ஏப்|ஆக|செப்|அக்|நவ|டிச)\.\s?(?=\d)")
_SHORT = dict(zip("ஜன பிப் மார் ஏப் ஆக செப் அக் நவ டிச".split(), "ஜனவரி பிப்ரவரி மார்ச் ஏப்ரல் ஆகஸ்ட் செப்டம்பர் அக்டோபர் நவம்பர் டிசம்பர்".split()))


def spell_out(text: str) -> str:
    """Tamil digits and shortened months in their usual form. Only for comparing, never for showing."""
    text = unicodedata.normalize("NFC", text).translate(str.maketrans("௦௧௨௩௪௫௬௭௮௯", "0123456789"))
    return _SHORT_MONTH.sub(lambda found: f"{_SHORT[found[1]]} ", text).replace("ஆகஸ்டு", "ஆகஸ்ட்")


def _flat(text: str) -> str:
    return unicodedata.normalize("NFKC", spell_out(text))


def _values(text: str) -> dict[float, str]:
    """Every figure in the text, as a number and as it was written."""
    found = {}
    for match in _FIGURE.finditer(text):
        digits = match[1].replace(",", "").replace(":", ".")
        if digits.count(".") > 1:
            continue
        found[round(float(digits) * _SCALES.get((match[2] or "").lower(), 1), 4)] = match[0].strip()
    return found


def missing_figures(claim: str, evidence: str) -> list[str]:
    """Figures of the claim that the evidence does not give. Dates and names with numbers are left out."""
    claim, evidence = _flat(claim), _flat(evidence)
    for pattern in (_DATE, _YEAR, _NAME):
        claim = pattern.sub(" ", claim)
    given = set(_values(evidence))
    lowered = evidence.lower()
    given |= {number for word, number in _WORDS.items() if re.search(rf"(?<![a-z\u0b80-\u0bff]){word}(?![a-z\u0b80-\u0bff])", lowered)}

    def stated(value: float) -> bool:
        # 90,000 is a fair way to report 90,132, and 5 to report 5.2. But 10 is not 14.
        if value in given:
            return True
        if value >= 1000:
            step = 10 ** (len(str(int(value))) - len(str(int(value)).rstrip("0")))
            return any(round(other / step) * step == value for other in given)
        return any(other != int(other) and round(other) == value for other in given)

    return [written for value, written in _values(claim).items() if not stated(value)]


def claimed_period(claim: str) -> str | None:
    """The time in a claim as "2026" or "2026-12". None if it names no year, or more than one."""
    claim = _flat(claim)
    years = set(_YEAR.findall(claim))
    if len(years) != 1:
        return None
    months = {match[0] for match in _MONTH_NAME.finditer(claim)}
    year = years.pop()
    return f"{year}-{_FULL_NAMES[months.pop()]:02}" if len(months) == 1 else year


def predates(period: str | None, published: str | None, text: str) -> bool:
    """True if a report was published before the claimed time and does not name that year itself."""
    return bool(period and published) and published[:len(period)] < period and period[:4] not in text


def names_the_time(period: str, published: str | None, text: str) -> bool:
    """True if the text gives the claimed year, or the claimed month in a report of that year."""
    if period[:4] in text:
        return True
    months = {_FULL_NAMES[match[0]] for match in _MONTH_NAME.finditer(_flat(text))}
    return len(period) > 4 and (published or "")[:4] == period[:4] and int(period[5:]) in months
