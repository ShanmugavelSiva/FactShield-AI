"""Investigations and comparisons as Markdown documents. They contain no conversation and no workspace data."""

from __future__ import annotations

import re

from app.rag.models import Comparison, DifferenceKind, EvidenceKind, Reference, SavedInvestigation, SourceReport, TimelineKind

_STANCES = (("supports", "Supporting evidence"), ("contradicts", "Contradicting evidence"), ("context", "Related context"))


def _plain(text: object) -> str:
    """Publisher text must not become links, images or HTML in the document."""
    return re.sub(r"([\\`*_\[\]<>#|!])", r"\\\1", " ".join(str(text or "").split()))


def _link(url: str) -> str:
    return "<" + re.sub(r"[<>\s]", "", url) + ">"


def _date(value: str | None) -> str:
    return value[:10] if value else "date unknown"


def _source(source: SourceReport) -> str:
    return (
        f"{_plain(source.title or 'No headline')}. {_plain(source.publisher or 'Unknown publisher')}, "
        f"{_date(source.publication_date)}, {source.extraction_status.value.replace('_', ' ').lower()}. {_link(source.url)}"
    )


def to_markdown(case: SavedInvestigation) -> str:
    report = case.report
    lines = [
        f"# {_plain(case.title)}", "",
        f"**Overall verdict:** {report.verdict.value if report.verdict else 'No verdict'}  ",
        f"**Investigated:** {case.created_at[:16].replace('T', ' ')} UTC", "", _plain(report.explanation), "",
        "## Submitted", "", _plain(case.submission.text or ""),
    ]
    if case.submission.url:
        lines += ["", f"From: {_link(case.submission.url)}"]
    for number, claim in enumerate(report.claims, start=1):
        lines += [
            "", f"## Claim {number}: {_plain(claim.text)}", "",
            f"**Verdict:** {claim.verdict.value if claim.verdict else 'No verdict'}", "", _plain(claim.explanation),
        ]
        for stance, title in _STANCES:
            items = [item for item in claim.evidence if item.stance.value == stance]
            if items:
                lines += ["", f"### {title}", ""]
            for item in items:
                origin = "headline" if item.kind is EvidenceKind.HEADLINE else "article"
                lines += [
                    f"> {_plain(item.quote)}", ">",
                    f"> {_plain(item.publisher or 'Unknown publisher')}, {_date(item.publication_date)}"
                    f" ({origin}) {_link(item.url)}", "",
                ]
        if claim.limitations:
            lines += ["", "### Limitations", "", *(f"- {_plain(note)}" for note in claim.limitations)]
    if report.skipped_claims:
        lines += ["", "## Not checked", "", *(f"- {_plain(claim)}" for claim in report.skipped_claims)]
    lines += ["", "## Sources", ""]
    for source in report.sources:
        lines.append(f"- {_source(source)}")
    if not report.sources:
        lines.append("No sources were found.")
    if case.timeline.entries:
        lines += ["", "## Timeline", ""]
        for entry in case.timeline.entries:
            verb = "published" if entry.kind is TimelineKind.PUBLISHED else "date mentioned"
            lines.append(f"- {entry.date[:10]} ({verb}): {_plain(entry.text)}, {_plain(entry.publisher or 'Unknown publisher')}")
    return "\n".join([*lines, "", "---", "", _plain(report.note), ""])


_DIFFERENCES = (
    (DifferenceKind.CONTRADICTION, "Contradictions"), (DifferenceKind.COMMON, "What both report"),
    (DifferenceKind.DIFFERENT_TIME, "Different moments"), (DifferenceKind.DIFFERENT_EMPHASIS, "Different emphasis"),
    (DifferenceKind.ONLY_A, "Only in article A"), (DifferenceKind.ONLY_B, "Only in article B"),
)


def comparison_to_markdown(item: Comparison) -> str:
    def quotes(side: str, references: list[Reference]) -> list[str]:
        return [
            line for reference in references for line in (
                f"> {_plain(reference.text)}", ">",
                f"> Article {side}: {_plain(reference.publisher or 'Unknown publisher')}, {_date(reference.publication_date)}"
                f" {_link(reference.url or '')}", "",
            )
        ]

    lines = [
        "# Comparison of two articles", "", f"**Compared:** {item.created_at[:16].replace('T', ' ')} UTC", "",
        f"- Article A: {_source(item.a)}", f"- Article B: {_source(item.b)}", "", _plain(item.explanation),
    ]
    for kind, title in _DIFFERENCES:
        points = [point for point in item.points if point.kind is kind]
        if points:
            lines += ["", f"## {title}", ""]
        for point in points:
            lines += [f"**{_plain(point.summary)}**", "", *quotes("A", point.a), *quotes("B", point.b)]
    if item.limitations:
        lines += ["", "## Limitations", "", *(f"- {_plain(note)}" for note in item.limitations)]
    note = "AI-assisted comparison. Quotes are copied from the articles by code, but choosing and summarising them is automated."
    return "\n".join([*lines, "", "---", "", note, ""])
