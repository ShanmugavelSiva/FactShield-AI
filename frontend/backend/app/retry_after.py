"""Shared reading of the HTTP Retry-After header."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


def retry_after_seconds(value: str | None) -> float | None:
    """Read a Retry-After header given as seconds or as an HTTP date; None if unusable."""
    text = str(value or "").strip()
    if text.isascii() and text.isdigit():
        return max(1, int(text))
    try:
        target = parsedate_to_datetime(text)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        return max(1, (target - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None
