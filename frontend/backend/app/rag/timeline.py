"""Order what is known by date. Nothing is estimated: undated sources are listed separately."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone

from app.rag.models import CitedEvidence, SourceReport, Timeline, TimelineEntry, TimelineKind

_MONTHS = {
    name: number for number, names in enumerate((
        ("january", "jan", "ஜனவரி"), ("february", "feb", "பிப்ரவரி"), ("march", "mar", "மார்ச்"),
        ("april", "apr", "ஏப்ரல்"), ("may", "மே"), ("june", "jun", "ஜூன்"), ("july", "jul", "ஜூலை"),
        ("august", "aug", "ஆகஸ்ட்"), ("september", "sep", "sept", "செப்டம்பர்"), ("october", "oct", "அக்டோபர்"),
        ("november", "nov", "நவம்பர்"), ("december", "dec", "டிசம்பர்"),
    ), start=1) for name in names
}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATES = (
    re.compile(rf"(?<!\d)(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m>{_MONTH})\.?,?\s+(?P<y>\d{{4}})(?!\d)", re.IGNORECASE),
    re.compile(rf"(?<!\w)(?P<m>{_MONTH})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>\d{{4}})(?!\d)", re.IGNORECASE),
    re.compile(r"(?<!\d)(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})(?!\d)"),
)


def dates_in(text: str) -> list[str]:
    """Only complete dates. "Last March" or "8 March" would need a guess."""
    found = set()
    for pattern in _DATES:
        for match in pattern.finditer(text):
            month = match["m"].lower()
            try:
                day = date(int(match["y"]), _MONTHS.get(month) or int(month), int(match["d"]))
            except ValueError:
                continue
            if 1800 <= day.year <= datetime.now(timezone.utc).year + 50:
                found.add(day.isoformat())
    return sorted(found)


def build_timeline(sources: list[SourceReport], evidence: list[CitedEvidence]) -> Timeline:
    entries = [
        TimelineEntry(
            date=source.publication_date, kind=TimelineKind.PUBLISHED, source_id=source.source_id,
            text=source.title or "Untitled report", publisher=source.publisher, url=source.url,
        )
        for source in sources if source.publication_date
    ]
    seen = set()
    for item in evidence:
        for day in dates_in(item.quote):
            if (day, item.quote) not in seen:
                seen.add((day, item.quote))
                entries.append(TimelineEntry(
                    date=day, kind=TimelineKind.MENTIONED, source_id=item.source_id, text=item.quote,
                    publisher=item.publisher, url=item.url,
                ))
    entries.sort(key=lambda entry: (entry.date[:10], entry.kind is TimelineKind.PUBLISHED, entry.date, entry.source_id))
    return Timeline(entries=entries, undated=[source.source_id for source in sources if not source.publication_date])
