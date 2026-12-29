"""Split full articles into passages that can be searched and quoted.

A passage is always an exact slice of the article text, so a quote can be traced to its place.
"""

from __future__ import annotations

import re
import unicodedata

from app.evidence.claims import normalize_for_match, split_sentences
from app.rag.config import ChunkLimits
from app.rag.models import Article, Chunk, ExtractionStatus

# A full stop after these does not end a sentence. Joining too much is safe; cutting is not.
_TITLE = re.compile(
    r"(?:^|[\s(\"'“‘])(?:Dr|Mr|Mrs|Ms|Prof|St|Gen|Col|Lt|Capt|Sen|Rep|Gov|Hon|Smt|Shri|vs|[A-Z]"
    r"|திரு|டாக்டர்|[அ-ஹ][\u0bbe-\u0bcd]?)\.$"
)
_BEFORE_NUMBER = re.compile(
    r"(?:^|[\s(])(?:Rs|No|Nos|Art|Sec|Fig|approx|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec"
    r"|ரூ|எண்|ஜன|பிப்|மார்|ஏப்|ஆக|செப்|அக்|நவ|டிச)\.$", re.IGNORECASE,
)
Span = tuple[int, int]


def sentence_spans(text: str, start: int = 0) -> list[Span]:
    """Return (start, end) for each sentence of one paragraph."""
    spans: list[Span] = []
    position = 0
    for piece in split_sentences(text):
        begin = text.index(piece, position)
        position = begin + len(piece)
        if spans:
            previous = text[spans[-1][0]:spans[-1][1]]
            if (
                _TITLE.search(previous)
                or (_BEFORE_NUMBER.search(previous) and piece[0].isdigit())
                or (previous.endswith(".") and piece[0].islower())
            ):
                spans[-1] = (spans[-1][0], position)
                continue
        spans.append((begin, position))
    return [(start + begin, start + end) for begin, end in spans]


def _split_long(text: str, span: Span, limit: int) -> list[Span]:
    """Cut a sentence longer than a passage, at a clause or a space beside ordinary words."""
    parts: list[Span] = []
    begin, end = span
    while end - begin > limit:
        # Two more characters, so the rules below can see what follows a space at the limit.
        window = text[begin:begin + limit + 2]
        cut = 0
        for pattern in (r"[;:,،]\s+(?!\d)", r"(?<![\dA-Z.])(?<!\d[.,])\s+(?![\dA-Z(])", r"\s+"):
            cut = max((match.end() for match in re.finditer(pattern, window) if limit // 2 < match.end() <= limit), default=0)
            if cut:
                break
        if not cut:
            # Text without spaces: never separate a letter from its vowel sign.
            cut = limit
            while cut > 1 and unicodedata.category(text[begin + cut])[0] == "M":
                cut -= 1
        parts.append((begin, begin + len(text[begin:begin + cut].rstrip())))
        begin += cut
    return parts + [(begin, end)]


def chunk_article(article: Article, limits: ChunkLimits = ChunkLimits()) -> list[Chunk]:
    """Return passages of a full article. Headlines and failed extractions give none."""
    text = article.article_text
    if article.extraction_status is not ExtractionStatus.FULL_ARTICLE or not text:
        return []
    # (start, end, paragraph number, whether this is a whole sentence)
    units: list[tuple[int, int, int, bool]] = []
    position = 0
    for number, paragraph in enumerate(text.split("\n")):
        for span in sentence_spans(paragraph, position):
            parts = _split_long(text, span, limits.max_chars)
            units += [(begin, end, number, len(parts) == 1) for begin, end in parts if end > begin]
        position += len(paragraph) + 1

    groups: list[list[int]] = []
    current: list[int] = []
    for index, (_, end, number, _) in enumerate(units):
        if current:
            size = end - units[current[0]][0]
            filled = units[current[-1]][1] - units[current[0]][0]
            new_paragraph = number != units[current[-1]][2]
            if size > limits.max_chars or (new_paragraph and filled >= limits.target_chars):
                groups.append(current)
                current = _overlap(units, current, end, limits)
        current.append(index)
    if current:
        groups.append(current)
    # A tiny last passage has little meaning alone, so it joins the one before it.
    if len(groups) > 1:
        fresh = [index for index in groups[-1] if index not in groups[-2]]
        added = units[fresh[-1]][1] - units[fresh[0]][0]
        total = units[fresh[-1]][1] - units[groups[-2][0]][0]
        if added < limits.min_chars and total <= limits.max_chars + limits.min_chars:
            groups[-2:] = [groups[-2] + fresh]

    chunks: list[Chunk] = []
    seen: set[str] = set()
    for group in groups:
        begin, end = units[group[0]][0], units[group[-1]][1]
        body = text[begin:end]
        key = normalize_for_match(body)
        if key in seen or not any(char.isalnum() for char in body):
            continue
        seen.add(key)
        chunks.append(Chunk(
            chunk_id=f"{article.article_id}_{(article.content_hash or '')[:8]}_{len(chunks)}",
            article_id=article.article_id, publisher=article.publisher, title=article.title,
            canonical_url=article.canonical_url, publication_date=article.publication_date,
            chunk_index=len(chunks), chunk_text=body, start=begin, end=end,
            sentences=[text[units[index][0]:units[index][1]] for index in group if units[index][3]],
        ))
    return chunks


def _overlap(units: list, group: list[int], next_end: int, limits: ChunkLimits) -> list[int]:
    """Repeat the last sentences for context, if they are short and leave room for the next one."""
    if not limits.overlap_sentences or len(group) <= limits.overlap_sentences:
        return []
    kept = group[-limits.overlap_sentences:]
    begin = units[kept[0]][0]
    small = units[kept[-1]][1] - begin <= limits.max_overlap_chars
    return kept if small and next_end - begin <= limits.max_chars else []
