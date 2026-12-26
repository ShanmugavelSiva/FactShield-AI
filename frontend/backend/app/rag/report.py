"""An investigation as a Markdown document. It contains no conversation and no workspace data."""

from __future__ import annotations

import re

from app.rag.models import EvidenceKind, SavedInvestigation, TimelineKind

_STANCES = (("supports", "Supporting evidence"), ("contradicts", "Contradicting evidence"), ("context", "Related context"))


def _plain(text: object) -> str:
    """Publisher text must not become links, images or HTML in the document."""
    return re.sub(r"([\\`*_\[\]<>#|!])", r"\\\1", " ".join(str(text or "").split()))


def _link(url: str) -> str:
    return "<" + re.sub(r"[<>\s]", "", url) + ">"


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
                    f"> {_plain(item.publisher or 'Unknown publisher')}, {(item.publication_date or 'date unknown')[:10]}"
                    f" ({origin}) {_link(item.url)}", "",
                ]
        if claim.limitations:
            lines += ["", "### Limitations", "", *(f"- {_plain(note)}" for note in claim.limitations)]
    lines += ["", "## Sources", ""]
    for source in report.sources:
        lines.append(
            f"- {_plain(source.title or 'No headline')}. {_plain(source.publisher or 'Unknown publisher')}, "
            f"{(source.publication_date or 'date unknown')[:10]}, "
            f"{source.extraction_status.value.replace('_', ' ').lower()}. {_link(source.url)}"
        )
    if not report.sources:
        lines.append("No sources were found.")
    if case.timeline.entries:
        lines += ["", "## Timeline", ""]
        for entry in case.timeline.entries:
            verb = "published" if entry.kind is TimelineKind.PUBLISHED else "date mentioned"
            lines.append(f"- {entry.date[:10]} ({verb}): {_plain(entry.text)}, {_plain(entry.publisher or 'Unknown publisher')}")
    return "\n".join([*lines, "", "---", "", _plain(report.note), ""])
