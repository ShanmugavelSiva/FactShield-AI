"""Does a sentence address the claim itself, or only the same subject?

Gemini proposes which sentences count. These rules compare words, durations and dates, so that a
sentence about a related event cannot decide a claim, and a report that Gemini left out is noticed.
They do not understand meaning, and they cannot compare a claim with a sentence in another language.
"""

from __future__ import annotations

import re
import unicodedata

from app.evidence.assessment import is_forecast
from app.evidence.claims import _PRONOUN, _QUALIFIERS, normalize_for_match
from app.evidence.language import comparable
from app.rag.figures import _FIGURE, _FULL_NAMES, _MONTH_NAME, _SCALES, _WORDS, _YEAR, spell_out
from app.rag.models import NumberedSentence
from app.rag.store import _STOP_WORDS

# Below this share of common words, a sentence cannot support a claim.
MIN_SUPPORT = 0.45
# A duration belongs to one event, so most words that describe the event must be there.
MIN_SAME_EVENT = 0.6
# A sentence that Gemini did not weigh is only held against a claim if it is clearly about the same thing.
MIN_OVERLOOKED = 0.75

# Vowel signs are part of a word, but not letters for Python.
_WORD = re.compile(r"(?:[^\W\d_]|[\u0300-\u036f\u0900-\u0dff])+")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_ENDING = re.compile(r"(?:ings?|ed|ern|es|ly|e|s)$")
_NO_CONTENT = _STOP_WORDS | frozenset(
    "after about around over under into than then there these those they he she his her but not also said says did does do "
    "take takes took taken last "
    "ஆகும் ஆகிறது என்று என்ற என உள்ளது உள்ள இது அது இந்த அந்த ஒரு மற்றும் ஆனால் இல் ல் ம் அன்று ஆம் தேதி வரை இருந்து மூலம் பிறகு "
    "பின் கடந்த தெரிவித்துள்ளது கூறினார்".split()
)
_UNITS = {
    "minute": r"minutes?|நிமிட", "hour": r"hours?|மணி\s?நேர", "day": r"days?|நாட்க|நாள்|நாளி|நாட்", "week": r"weeks?|வார",
    "month": r"months?|மாத", "year": r"years?|ஆண்டு|வருட",
}
_DURATION = {
    unit: re.compile(
        rf"(?<![\w.,])(\d+(?:\.\d+)?|{'|'.join(sorted(_WORDS, key=len, reverse=True))})[\s-]*(?:{pattern})(?![a-z])"
    ) for unit, pattern in _UNITS.items()
}
_UNIT_WORD = re.compile("|".join(_UNITS.values()))
# Different moments of one story. A report about one of them says nothing about the other.
_STAGES = {
    name: re.compile(pattern) for name, pattern in {
        "launch": r"\blaunch(?:ed|es|ing)?\b|\blift(?:ed)?[ -]?off\b|\bblast(?:ed)? off\b|ஏவப்ப|ஏவிய|ஏவின|விண்ணில் செலுத்த",
        "orbit": r"\borbit|\bgravity\b|சுற்றுப்பாதை|சுற்றுவட்டப்பாதை|ஈர்ப்பு விசைப்பகுதி",
        "landing": r"\blanded\b|\blanding\b|\btouch(?:ed)?[ -]?down\b|தரையிற",
        "arrival": r"\breach(?:ed|es|ing)?\b|சென்றடை",
        "proposal": r"\bpropos(?:ed|es|al)\b|\bannounc(?:ed|es|ement)\b|முன்மொழி",
        "approval": r"\bapprov(?:ed|es|al)\b|ஒப்புதல்",
        "completion": r"\bcomplet(?:ed|ion)\b|\bfinished\b|நிறைவடை|முடிவடை|கட்டி முடிக்க",
        "arrest": r"\barrest(?:ed|s)?\b|கைது",
        "conviction": r"\bconvict(?:ed|ion)\b|\bsentenced\b|\bfound guilty\b|தண்டனை",
    }.items()
}
_APART = [
    {"launch", "orbit"}, {"launch", "landing"}, {"orbit", "landing"}, {"orbit", "arrival"}, {"proposal", "approval"}, {"proposal", "completion"},
    {"approval", "completion"}, {"arrest", "conviction"},
]
# A figure that the sentence itself calls outdated.
_EARLIER = re.compile(r"\b(?:earlier|previously|initially|initial|at first|until then)\b|முன்னதாக|முதலில்|இதற்கு முன்")
_SERIES = re.compile(r"((?:[^\W\d_]|[\u0b80-\u0bff]){3,})\s?[-–]\s?(\d{1,3})(?![\d.])")
_PLACE = re.compile(r"\b(in|at|near|from) ([A-Z][a-z]+)\b")
_WEEKDAYS = frozenset("monday tuesday wednesday thursday friday saturday sunday".split())
_PARTS = re.compile(r"\s(?:and|but|while|மற்றும்|ஆனால்)\s|;")


def _flat(text: str) -> str:
    return unicodedata.normalize("NFC", normalize_for_match(text))


def _stem(word: str) -> str:
    short = _ENDING.sub("", word)
    return short if len(short) >= 3 else word


def same_word(word: str, other: str) -> bool:
    """True for two forms of one word. Tamil adds long endings, so there the beginnings are compared."""
    if word == other:
        return True
    if word.isascii() or other.isascii():
        return word.isascii() and other.isascii() and _stem(word) == _stem(other)
    shared = 0
    for left, right in zip(word, other):
        if left != right:
            break
        shared += 1
    return shared >= 3 and (shared >= 0.4 * len(word) or (len(other) - shared <= 2 and len(word) - shared <= 7))


def words_of(text: str) -> list[str]:
    """The words with a meaning of their own, without numbers and units of time."""
    found = (
        word for word in _WORD.findall(_flat(text))
        if word not in _NO_CONTENT and word not in _WORDS and not _UNIT_WORD.match(word)
    )
    return [word for word in dict.fromkeys(found) if len(word) > 1]


def coverage(words: list[str], text: str) -> float:
    given = set(_WORD.findall(_flat(text)))
    return sum(any(same_word(word, other) for other in given) for word in words) / len(words) if words else 0.0


def numbers_of(text: str) -> set[str]:
    flat = _flat(text)
    spelled = {str(_WORDS[word]) for word in _WORD.findall(flat) if word in _WORDS}
    return {number.replace(",", "") for number in _NUMBER.findall(flat)} | spelled


def durations(text: str) -> dict[str, set[float]]:
    """{"day": {40.0}} for "40 days". A year such as 2026 is a date."""
    flat, found = _flat(text), {}
    for unit, pattern in _DURATION.items():
        values = {float(_WORDS.get(value, value)) for value in pattern.findall(flat)}
        values = {value for value in values if not (unit == "year" and 1900 <= value < 2100)}
        if values:
            found[unit] = values
    return found


def days(text: str) -> set[tuple[int, int]]:
    """The (month, day) of every date with a written month.

    In "சந்திரயான்-3 ஜூலை 14" only one number is the day, so numbers on both sides are possible days.
    """
    found = set()
    text = unicodedata.normalize("NFKC", spell_out(text))
    for match in _MONTH_NAME.finditer(text):
        before = re.search(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?$", text[:match.start()])
        after = re.match(r"[்]?\s+(\d{1,2})(?:st|nd|rd|th)?(?!\d)", text[match.end():])
        found |= {(_FULL_NAMES[match[0]], int(number[1])) for number in (before, after) if number and 1 <= int(number[1]) <= 31}
    return found


def _with_subject(item: NumberedSentence, title: str | None) -> str:
    """ "He won it there" gets its subject from the text before it."""
    if _PRONOUN.search(normalize_for_match(item.text)):
        return f"{title or ''} {item.context_before or ''} {item.text}"
    return item.text


def other_time(claim: str, text: str) -> bool:
    """True if both give a duration in the same unit, or both give a day, and none of them agree."""
    claimed, given = durations(claim), durations(text)
    if any(unit in given and not values & given[unit] for unit, values in claimed.items()):
        return True
    return bool(days(claim) and days(text)) and not days(claim) & days(text)


def other_stage(claim: str, text: str) -> bool:
    """True if the text is about another moment, such as the landing instead of the launch."""
    claimed, given = ({name for name, pattern in _STAGES.items() if pattern.search(_flat(item))} for item in (claim, text))
    return not claimed & given and any(pair & claimed and pair & given for pair in _APART)


def other_subject(claim: str, text: str) -> bool:
    """True if the text names only another one of a series, such as Chandrayaan-2 instead of Chandrayaan-3."""
    def series(item: str) -> dict[str, set[str]]:
        found: dict[str, set[str]] = {}
        for name, number in _SERIES.findall(_flat(item)):
            found.setdefault(name, set()).add(number)
        return found

    claimed, given = series(claim), series(text)
    return any(name in given and not numbers & given[name] for name, numbers in claimed.items())


def _measures(text: str) -> dict[str, set[float]]:
    """{"people": {14.0}} for "14 people". Durations, dates and names with numbers are left out."""
    text, found = _flat(text), {}
    for match in _FIGURE.finditer(text):
        after = re.match(r"\s*(%|(?:[^\W\d_]|[\u0b80-\u0bff])+)", text[match.end():])
        digits = match[1].replace(",", "").replace(":", ".")
        unit = after[1] if after else ""
        if (
            not unit or digits.count(".") > 1 or unit in _NO_CONTENT or _UNIT_WORD.match(unit) or _YEAR.fullmatch(match[1])
            or _MONTH_NAME.match(unit.capitalize()) or re.search(r"[^\W\d_]\s?-\s?$", text[:match.start()])
        ):
            continue
        unit = {"percent": "%", "per": "%", "சதவீதம்": "%", "சதவீத": "%"}.get(unit, _stem(unit) if unit.isascii() else unit)
        found.setdefault(unit, set()).add(float(digits) * _SCALES.get((match[2] or "").lower(), 1))
    return found


def _other_measure(claim: str, text: str) -> bool:
    """True if both count the same thing and the numbers differ by more than rounding."""
    given = _measures(text)
    return any(
        unit in given and not any(abs(value - other) <= 0.05 * max(value, other) for value in values for other in given[unit])
        for unit, values in _measures(claim).items()
    )


def _other_place(claim: str, text: str) -> bool:
    """True for "in Mumbai" against "in Delhi". Tamil places have no such mark and are not compared."""
    def places(item: str) -> dict[str, set[str]]:
        found: dict[str, set[str]] = {}
        for word, name in _PLACE.findall(item):
            if name not in _FULL_NAMES:
                found.setdefault(word, set()).add(name)
        return found

    claimed, given = places(claim), places(text)
    return any(word in given and not names & given[word] and not any(name in text for name in names) for word, names in claimed.items())


def _other_year(claim: str, text: str) -> bool:
    """Reports that name different years are probably about different events."""
    claimed, given = set(_YEAR.findall(claim)), set(_YEAR.findall(text))
    return bool(claimed and given) and not claimed & given


def cannot_support(claim: str, item: NumberedSentence, title: str | None) -> bool:
    """True if the sentence is not about what the claim asserts, although it may be about its subject."""
    if not comparable(claim, item.text):
        return False  # words prove nothing here, see hold_back_other_languages
    if other_time(claim, item.text) or other_stage(claim, item.text) or other_subject(claim, item.text):
        return True
    text = _with_subject(item, title)
    words = words_of(claim)
    if durations(claim) and coverage(words, text) < MIN_SAME_EVENT:
        return True
    numbers = numbers_of(claim)
    # The sentence before it often names the subject.
    near = f"{item.context_before or ''} {text}"
    shared = coverage(words, near) * len(words) + len(numbers & numbers_of(near))
    return shared < MIN_SUPPORT * (len(words) + len(numbers))


def unproven_part(claim: str, supporting: list[tuple[NumberedSentence, str | None]]) -> str | None:
    """The part of "A happened and B happened" that no supporting sentence is about."""
    parts = [part.strip() for part in _PARTS.split(unicodedata.normalize("NFC", claim))]
    if len(parts) < 2 or not all(comparable(claim, item.text) for item, _ in supporting):
        return None
    text = " ".join(_with_subject(item, title) for item, title in supporting)
    earlier: list[str] = []
    for part in parts:
        # Words that the parts share, such as the subject, do not show that this part is covered.
        words = [word for word in words_of(part) if not any(same_word(word, other) for other in earlier)]
        earlier += words
        if len(words) >= 2 and coverage(words, text) <= 1 / 3:
            return part
    return None


def _denies(text: str) -> bool:
    flat = _flat(text)
    return any(_QUALIFIERS[name].search(flat) for name in ("not", "denied"))


def names_in(text: str) -> list[str]:
    """Words with a capital letter that can be names, in small letters. The first word of a sentence may be an ordinary one."""
    words = dict.fromkeys(re.findall(r"\b[A-Z][a-zA-Z]+\b", text))
    return [word.casefold() for word in words if word.casefold() not in _NO_CONTENT | _WEEKDAYS and word not in _FULL_NAMES]


def _names_the_subject(claim: str, text: str) -> bool:
    """False if the text leaves open who or what it is about. It may then be about something similar."""
    given = _WORD.findall(_flat(text))
    series = {name for name, _ in _SERIES.findall(_flat(claim))}
    if not all(any(same_word(name, word) for word in given) for name in series):
        return False
    capitals = names_in(claim)
    return not capitals or any(same_word(name, word) for name in capitals for word in given)


def _same_event(claim: str, item: NumberedSentence, share: float) -> bool:
    words = words_of(claim)
    found = coverage(words, item.text)
    return (
        comparable(claim, item.text) and found >= share and found * len(words) >= min(3, len(words)) and len(words) >= 2
        and _names_the_subject(claim, item.text) and not is_forecast(item.text) and not other_subject(claim, item.text) and not _other_year(claim, item.text)
        and not item.text.rstrip().endswith("?") and not _EARLIER.search(_flat(item.text))
    )


def speaks_against(claim: str, item: NumberedSentence) -> bool:
    """True if the sentence is about the same event, but gives another time, number or place, or denies it.

    This does not prove a contradiction. It only shows that the claim is not settled without it.
    """
    # Two shared words are too few to recognize an event.
    if len(words_of(claim)) < 3 or not _same_event(claim, item, MIN_OVERLOOKED):
        return False
    return (
        other_time(claim, item.text) or _other_measure(claim, item.text) or _other_place(claim, item.text)
        or (_denies(item.text) and not _denies(claim))
    )


def states(claim: str, item: NumberedSentence) -> bool:
    """True if the sentence has nearly all words and all numbers of the claim and does not deny it."""
    return (
        len(words_of(claim)) >= 3 and _same_event(claim, item, 0.9) and numbers_of(claim) <= numbers_of(item.text)
        and _denies(claim) == _denies(item.text) and not other_stage(claim, item.text)
    )
