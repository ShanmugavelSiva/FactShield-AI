"""Orchestrates extraction, retrieval and assessment for one investigation.

Search and LLM access are injected, so this module holds no provider configuration and
a later hybrid retriever can replace the news search without changing the API.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Callable

from app.evidence.assessment import overall_verdict, request_assessments, resolve_with_notes
from app.evidence.claims import GenerateJson, extract_claims
from app.evidence.models import (
    ClaimInvestigation,
    EvidenceSource,
    Investigation,
    SearchStatus,
    Verdict,
)

SOURCES_PER_CLAIM = 5
SEARCH_WORKERS = 3
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
Search = Callable[[str, int], dict]


# The whole value must be a date. The parser below ignores any text that follows one.
_DATE = re.compile(
    r"(?:[A-Za-z]{3,9},? +)?(?:\d{1,2}[ -]+[A-Za-z]{3,9}[ -]+\d{2,4}(?: +\d{1,2}:\d\d(?::\d\d)?)?|[A-Za-z]{3,9} +\d{1,2} +\d\d:\d\d:\d\d +\d{4})"
    r"(?: +(?:[+-]\d{4}|[A-Za-z]{1,5}))?(?: +\([A-Za-z ]{1,40}\))?", re.ASCII,
)


def parse_published_at(value: object) -> str | None:
    """Convert an RSS date to ISO 8601 UTC; never guess when it is missing or invalid."""
    if not isinstance(value, str) or len(value) > 100 or not _DATE.fullmatch(value.strip(" ")):
        return None
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        parsed = parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None
    # Feeds send the Unix epoch, in any time zone, when they have no date.
    if abs(parsed - _EPOCH) <= timedelta(days=1) or parsed > datetime.now(timezone.utc) + timedelta(days=1):
        return None
    return parsed.isoformat()


def _search_status(result: dict) -> SearchStatus:
    if result["sources"]:
        return SearchStatus.RESULTS_FOUND
    # A search that partly failed cannot show that nothing exists.
    if result.get("feed_errors"):
        return SearchStatus.SEARCH_UNAVAILABLE
    # No query means nothing was searchable in the claim, which is not an outage.
    if result["feed_available"] or not result["queries_tried"]:
        return SearchStatus.NO_MATCHES
    return SearchStatus.SEARCH_UNAVAILABLE


def _collect_sources(results: list[dict], retrieved_at: str) -> list[EvidenceSource]:
    """Merge per-claim results into one numbered list, one entry per URL."""
    by_url: dict[str, EvidenceSource] = {}
    for result in results:
        for item in result["sources"]:
            if item["url"] in by_url:
                continue
            by_url[item["url"]] = EvidenceSource(
                id=f"E{len(by_url) + 1}",
                title=item["title"],
                publisher=item["source"],
                url=item["url"],
                published_at=parse_published_at(item.get("published_at")),
                retrieved_at=retrieved_at,
                snippet=item.get("snippet") or "",
                query_used=item.get("query_used") or "",
            )
    return list(by_url.values())


def _unretrieved_explanation(status: SearchStatus) -> str:
    if status is SearchStatus.SEARCH_UNAVAILABLE:
        return "The news search is unavailable right now. This is not a verdict on the claim; retry later."
    return "No matching news results were found. That does not make the claim true or false."


def investigate(text: str, search: Search, generate_json: GenerateJson) -> Investigation:
    claims = extract_claims(text, generate_json)
    checked_at = datetime.now(timezone.utc).isoformat()
    if not claims:
        verdict, explanation = overall_verdict([])
        return Investigation(
            verdict=verdict,
            explanation=explanation,
            claims=[],
            sources=[],
            search_status=SearchStatus.NO_CLAIMS,
            checked_at=checked_at,
        )

    with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as pool:
        results = list(pool.map(lambda claim: search(claim.text, SOURCES_PER_CLAIM), claims))
    sources = _collect_sources(results, datetime.now(timezone.utc).isoformat())
    sources_by_id = {source.id: source for source in sources}

    claims_by_id = {f"C{index}": claim for index, claim in enumerate(claims, start=1)}
    raw = request_assessments(claims_by_id, sources, generate_json) if sources else {}

    investigated: list[ClaimInvestigation] = []
    for (claim_id, claim), result in zip(claims_by_id.items(), results):
        status = _search_status(result)
        verdict, explanation, evidence, conflicting, notes = resolve_with_notes(
            raw.get(claim_id), sources_by_id, claim.text
        )
        if verdict is Verdict.UNVERIFIED and not evidence and status is not SearchStatus.RESULTS_FOUND:
            explanation = _unretrieved_explanation(status)
        investigated.append(
            ClaimInvestigation(
                id=claim_id,
                text=claim.text,
                excerpt=claim.excerpt,
                verdict=verdict,
                explanation=explanation,
                conflicting_evidence=conflicting,
                evidence=evidence,
                limitations=notes,
                search_status=status,
                search_queries=result["queries_tried"],
            )
        )

    verdict, explanation = overall_verdict([claim.verdict for claim in investigated])
    if sources:
        overall_status = SearchStatus.RESULTS_FOUND
    elif all(_search_status(result) is SearchStatus.NO_MATCHES for result in results):
        overall_status = SearchStatus.NO_MATCHES
    else:
        overall_status = SearchStatus.SEARCH_UNAVAILABLE
    return Investigation(
        verdict=verdict,
        explanation=explanation,
        claims=investigated,
        sources=sources,
        search_status=overall_status,
        checked_at=checked_at,
    )
