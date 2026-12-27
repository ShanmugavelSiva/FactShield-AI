"""Does a comparison summary say more than its cited sentences?

Summaries are often English while the articles are Tamil, so words cannot simply be looked up.
Checked in both languages: names (by their consonants), numbers, dates, titles such as "minister", words
that make a strong statement, such as "leads", "only", "because" or "never", denials, and how many
things an "only" lists. In one language, most words of the summary must be in the sentences too.
These are checks of words. They do not prove the meaning of a summary, and the quotes always stand next to it.
"""

from __future__ import annotations

import re
import unicodedata

from app.evidence.assessment import is_forecast
from app.evidence.claims import _QUALIFIERS, normalize_for_match
from app.evidence.language import comparable, languages
from app.rag.figures import _FULL_NAMES, _MONTH_NAME, spell_out
from app.rag.relevance import coverage, days, names_in, numbers_of, words_of

# (what is said, wording in a summary, wording that states it in a sentence)
_STRONG = [
    (name, re.compile(said, re.IGNORECASE), re.compile(shown, re.IGNORECASE)) for name, said, shown in (
        ("who leads", r"\b(?:leads?|led|leading|heads|headed) (?:the|its|this|a|an|by)\b|தலைமை(?:யில்|யேற்|தாங்|\s?வகி)|வழிநடத்",
         r"\b(?:leads?|led|leading|heads?|headed|leadership|in charge)\b|தலைமை(?:யில்|யேற்|தாங்|\s?வகி)|வழிநடத்"),
        ("the word “only”", r"\b(?:only|solely|exclusively)\b(?! (?:article|one (?:article|report)))|மட்டும", r"\b(?:only|sole(?:ly)?|exclusively|just)\b|மட்டும|ஒரே"),
        ("the word “first”", r"\bfirst\b|\bmaiden\b|முதன்மு|முதல்(?!வ)|முதலாவ", r"\bfirst\b|\bmaiden\b|\b1st\b|முதன்மு|முதல்(?!வ)|முதலாவ"),
        ("a denial", r"\bden(?:y|ies|ied)\b|மறுத்த", r"\bden(?:y|ies|ied|ial)\b|\breject|\brefut|மறுத்|மறுப்பு"),
        ("an arrest", r"\barrest(?:s|ed)?\b|கைது", r"\barrest|\bdetain|\bcustody\b|கைது"),
        ("a resignation", r"\bresign(?:s|ed)?\b|ராஜினாமா", r"\bresign|\bstep(?:s|ped)? down\b|\bquit\b|ராஜினாமா|பதவி விலக"),
        ("a cause", r"\b(?:because|due to|caused?|causes|causing|led to|results? in|resulted in|as a result|thanks to|blamed on)\b|காரண|விளைவாக",
         r"\b(?:because|due to|cause|causes|caused|causing|led to|result(?:s|ed)?|thanks to|blamed?|so that|therefore)\b|காரண|விளைவ|இதனால்|எனவே|என்பதால்|தால்|னால்"),
        ("the word “all”", r"\b(?:all|every|everyone|entire|entirely|completely)\b|அனைத்து|எல்லா|முழுவதும்", r"\b(?:all|every\w*|entire\w*|whole|complete\w*|both|each)\b|அனைத்து|எல்லா|முழு"),
        ("the word “never”", r"\bnever\b|ஒருபோது", r"\bnever\b|\bno\b.*\bever\b|ஒருபோது|இதுவரை.*இல்லை"),
        ("who owns or is responsible", r"\b(?:owns|owned by|owner of|responsible for|in charge of|runs the)\b|பொறுப்ப|உரிமையாள", r"\b(?:own(?:s|ed|er|ers)?|responsib\w*|in charge|runs?|charge of)\b|பொறுப்ப|உரிமையாள|சொந்த"),
        ("an increase", r"\b(?:increas(?:e|ed|es|ing)|rose|risen|grew|raised)\b|உயர்ந்த|உயர்த்த|அதிகரி", r"\b(?:increas\w*|r[io]se\w*|rising|gr[eo]w\w*|rais\w*|higher|more than|up)\b|உயர்|அதிகரி|கூடுத"),
        ("a decrease", r"\b(?:decreas(?:e|ed|es|ing)|fell|fallen|dropped|declined|reduced|lowered)\b|குறைந்த|குறைக்க", r"\b(?:decreas\w*|f[ae]ll\w*|drop\w*|declin\w*|reduc\w*|low\w*|less|down|cut)\b|குறை|சரிந்"),
        ("a plan", r"\b(?:plans? to|planned|will|is to|are to)\b|திட்டமிட", r"\b(?:plan\w*|will|would|expect\w*|schedul\w*|to be|intend\w*|aims?|set to|going to|propos\w*)\b|திட்ட|உள்ள|வுள்ள|படும்|ும்(?=[\s.,]|$)"),
        ("a minister", r"\bminister\b|அமைச்சர்", r"\bminister|\bPM\b|அமைச்சர்|பிரதமர்|முதல்வர்"),
        ("a prime minister", r"\bprime minister\b|பிரதமர்", r"\bprime minister|\bPM\b|பிரதமர்"),
        ("a chief minister", r"\bchief minister\b|முதல்வர்|முதலமைச்சர்", r"\bchief minister|\bCM\b|முதல்வர்|முதலமைச்சர்"),
        ("a president", r"\bpresident\b|குடியரசுத் தலைவர்|அதிபர்|ஜனாதிபதி", r"\bpresident|தலைவர்|அதிபர்|ஜனாதிபதி"),
        ("a chairman", r"\b(?:chairman|chairperson|chairwoman|chief of)\b", r"\bchair(?:man|person|woman)?\b|\bchief\b|\bhead\b|தலைவர்|தலைமை"),
        ("a governor", r"\bgovernor\b|ஆளுநர்", r"\bgovernor|ஆளுநர்|கவர்னர்"),
        ("a director", r"\bdirector\b|இயக்குநர்|இயக்குனர்", r"\bdirector|இயக்குந|இயக்குன"),
        ("a judge", r"\bjudges?\b|நீதிபதி", r"\bjudge|\bjustice\b|நீதிபதி"),
        ("a mayor", r"\bmayor\b|மேயர்", r"\bmayor|மேயர்"),
        ("deaths", r"\b(?:killed|died|deaths?)\b|உயிரிழ|இறந்த|பலியா", r"\b(?:kill|die[ds]?\b|dead|deaths?|dying|fatal|toll|lives|bodies)|உயிரிழ|இறந்|இறப்பு|பலி|கொல்ல|மரண"),
    )
]
_NAME = re.compile(r"\b[A-Z][A-Za-z]+\b")
_ARTICLE = re.compile(r"\b[Aa]rticles? [AB]\b(?:'s)?|\b[AB]\b")
_TOKEN = re.compile(r"[^\W\d_](?:[^\W\d_]|[\u0b80-\u0bff])*")
# Letters that sound alike get one sign. Tamil writes one letter for "k" and "g", or "t" and "d".
_TAMIL = {
    **dict.fromkeys("க", "k"), **dict.fromkeys("சஜஸஷ", "s"), **dict.fromkeys("டதற", "t"), **dict.fromkeys("ஞஙநனண", "n"), "ம": "m",
    **dict.fromkeys("பஃ", "p"), "வ": "v", "ர": "r", **dict.fromkeys("லளழ", "l"), "ய": "", "ஹ": "",
}
_TAMIL_VOWELS = {
    **dict.fromkeys("அஆா", "a"), **dict.fromkeys("இஈஎஏஐிீெேை", "i"), **dict.fromkeys("உஊஒஓஔுூொோௌ", "u"),
}
_LATIN = {
    **dict.fromkeys("kgqc", "k"), **dict.fromkeys("sjzx", "s"), **dict.fromkeys("td", "t"), "n": "n", "m": "m", **dict.fromkeys("pbf", "p"),
    **dict.fromkeys("vw", "v"), "r": "r", "l": "l",
}
_LATIN_VOWELS = {"a": "a", "e": "i", "i": "i", "o": "u", "u": "u"}


def _sounds(word: str, vowels: bool = False) -> str:
    """The consonants of a word: "srkt" for both Sriharikota and ஸ்ரீஹரிகோட்டா."""
    word = unicodedata.normalize("NFC", word).casefold()
    tamil = any("\u0b80" <= char <= "\u0bff" for char in word)
    signs = []
    if tamil:
        # "ற்ற" and "ட்ட" are one sound, and க்ஷ is a joined letter.
        for index, char in enumerate(word):
            if char in _TAMIL:
                signs.append(_TAMIL[char])
                following = word[index + 1:index + 2]
                if vowels and following != "்" and following not in _TAMIL_VOWELS:
                    signs.append("a")
            elif vowels and char in _TAMIL_VOWELS:
                signs.append(_TAMIL_VOWELS[char])
    else:
        for char in word.replace("sh", "s").replace("ch", "s").replace("th", "t").replace("ph", "p"):
            signs.append(_LATIN.get(char, "") or (_LATIN_VOWELS.get(char, "") if vowels else ""))
    return re.sub(r"(.)\1+", r"\1", "".join(signs))


def mentions(text: str, name: str) -> bool:
    text = unicodedata.normalize("NFC", text)
    if re.search(rf"(?<!\w){re.escape(name)}", text, re.IGNORECASE):
        return True
    acronym = name.isupper()
    wanted = _sounds(name, vowels=acronym)
    # Shorter patterns fit too many Tamil words to mean anything.
    if len(wanted) < 4:
        return False
    return any(
        _sounds(token, vowels=acronym).startswith(wanted) for token in _TOKEN.findall(text) if not token.isascii()
    )


def _is_name_in(article: str, name: str) -> bool:
    """Like `mentions`, but "The" or "Officials" at the start of a sentence is not a name."""
    if re.search(rf"(?<!\w){re.escape(name)}", article, re.IGNORECASE):
        return bool(re.search(rf"[a-z0-9,] {re.escape(name)}\b", article))
    return mentions(article, name)


def _is_unknown_name(summary: str, name: str, article: str) -> bool:
    """True if an English article does not have a name that the summary writes in the middle of a sentence."""
    if name in _FULL_NAMES or languages(article) != {"english"} or not re.search(rf"[a-z,] {re.escape(name)}\b", summary):
        return False
    return not re.search(rf"(?<!\w){re.escape(name)}", article, re.IGNORECASE)


def _names(summary: str) -> list[str]:
    text = _ARTICLE.sub(" ", summary)
    known = set(names_in(text))
    return [name for name in dict.fromkeys(_NAME.findall(text)) if len(name) > 2 and name.casefold() in known]


def missing_name(summary: str, cited: str, article: str) -> str | None:
    """A name that the article has elsewhere, but not in the cited sentences.

    A name that a Tamil article has nowhere may only be translated, so it proves nothing.
    """
    return next((
        name for name in _names(summary)
        if _is_name_in(article, name) and not mentions(cited, name) or _is_unknown_name(summary, name, article)
    ), None)


def share_a_name(summary: str, cited: str, near: str) -> bool:
    """True if a name of the summary is in both texts, so that both are about the same subject."""
    return any(mentions(cited, name) and mentions(near, name) for name in _names(summary))


def _denied(text: str) -> bool:
    flat = normalize_for_match(unicodedata.normalize("NFC", text))
    return any(_QUALIFIERS[name].search(flat) for name in ("not", "denied", "never")) or "without" in flat


def _months(text: str) -> set[int]:
    return {_FULL_NAMES[match[0]] for match in _MONTH_NAME.finditer(unicodedata.normalize("NFKC", spell_out(text)))}


# "The plan for the bridge" does not say that the bridge exists.
_SPEAKS_OF_PLANS = re.compile(r"\b(?:plan|schedul|expect|propos|estimat|intend|intention|forecast|predict|target|goal|aim|would|could|might)\w*|திட்ட|எதிர்பார்|உத்தேச", re.IGNORECASE)
# A verb in the past, but not one for speaking or writing: "ISRO announced" only repeats the sentence.
_PAST = re.compile(
    r"\b(?!(?:report|announc|stat|explain|discuss|describ|mention|not|add|nam|call|bas|compar|claim|suggest|detail|relat|unit|limit)ed\b)[a-z]+ed\b"
    r"|\b(?:was|were|has|have|had|went|took|began|rose|fell|built|won|lost|left|came|reached|became|made|got|met)\b"
)


def _tells_an_event(summary: str) -> bool:
    if is_forecast(summary) or _SPEAKS_OF_PLANS.search(summary):
        return False
    return "tamil" in languages(summary) or bool(_PAST.search(summary))


def _unshown_detail(summary: str, cited: list[str], one_source: bool) -> str | None:
    text = " ".join(cited)
    missing = sorted(numbers_of(summary) - numbers_of(text) - {"1"})  # "one report" counts nothing
    if missing:
        return f"“{missing[0]}”"
    if days(summary) - days(text) and days(text) or _months(summary) - _months(text):
        return "that date"
    if _denied(summary) and not any(map(_denied, cited)):
        return "a denial"
    if one_source and cited and all(map(_denied, cited)) and not _denied(summary):
        return "it without the denial in them"
    if one_source and cited and all(map(is_forecast, cited)) and _tells_an_event(summary):
        return "that it has happened"
    words = words_of(_ARTICLE.sub(" ", summary))
    if one_source and len(words) >= 4 and comparable(summary, text) and coverage(words, text) < 1 / 3:
        return "most of what it says"
    return None


def _listed(text: str) -> int:
    """How many things "A, B and C" lists. Only the clause with the "only" counts."""
    return len([part for part in re.split(r",|\band\b|மற்றும்|&", text) if part.strip()])


def _too_short_list(summary: str, cited: list[str]) -> bool:
    """True if a sentence says "only A, B and C", and the summary "only A and B"."""
    said = re.search(r"\b(?:only|solely|exclusively)\b([^.;]*)", summary, re.IGNORECASE)
    if not said:
        return False
    # "only a lander and a rover, without an orbiter": the list ends where the next clause begins.
    clause = re.split(r",? (?:without|as|because|since|while|but|which|that)\b", said[1])[0]
    lists = [_listed(re.split(r"மட்டும", sentence)[0]) for sentence in cited if "மட்டும" in sentence]
    for sentence in cited:
        shown = re.search(r"\bonly\b([^.;]*)", sentence, re.IGNORECASE)
        if shown:
            lists.append(_listed(shown[1]))
    return any(1 < _listed(clause) < number for number in lists)


def overstated(summary: str, cited: list[str], one_source: bool = True) -> str | None:
    """What the summary states and no cited sentence does.

    `one_source` is False for a summary about how two articles differ, which has words of its own.
    """
    text = " ".join(unicodedata.normalize("NFC", sentence) for sentence in cited)
    flat = unicodedata.normalize("NFC", summary)
    for name, said, shown in _STRONG:
        if said.search(flat) and not shown.search(text):
            return name
    if _too_short_list(flat, cited):
        return "that its “only” list is complete"
    return _unshown_detail(flat, cited, one_source)


# Words that say what a name stands for.
_THING = re.compile(
    r"[\s\-'’]*(?:விண்கல|ராக்கெட்|செயற்கைக்கோள்|கப்பல்|spacecraft\b|rocket\b|satellite\b|probe\b|spaceship\b|warship\b|aircraft\b)", re.IGNORECASE
)


def is_thing(name: str, text: str) -> bool:
    """True if the texts call the name a spacecraft, a ship or the like, as in "Chandrayaan-3 spacecraft"."""
    loose = r"[\s\-]*".join(map(re.escape, re.findall(r"[^\W\d_](?:[^\W\d_]|[\u0b80-\u0bff])*|\d+", normalize_for_match(unicodedata.normalize("NFC", name)))))
    if not loose:
        return False
    flat = normalize_for_match(unicodedata.normalize("NFC", text))
    ends = [match.end() for match in re.finditer(rf"(?<!\w){loose}(?!\d)", flat)]
    named = sum(bool(_THING.match(flat, end)) for end in ends)
    # "NASA spacecraft" appears too, but NASA is mostly named without it. A number marks one of a series.
    return named >= (1 if name[-1:].isdigit() else max(2, 0.5 * len(ends)))
