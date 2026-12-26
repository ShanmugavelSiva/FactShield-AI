"""Request limits: body size, and how often a client may use the expensive endpoints.

Counts are kept in memory, so they apply per server process and restart with it.
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from typing import Callable

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse

MAX_BODY_BYTES = 1_000_000
MAX_CLIENTS = 10_000


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock, self._lock = clock, threading.Lock()
        self._used: dict[str, deque[float]] = {}

    def check(self, key: str, count: int, seconds: float) -> int | None:
        """Record one use. Returns None if allowed, otherwise the seconds to wait."""
        now = self._clock()
        with self._lock:
            used = self._used.setdefault(key, deque())
            while used and used[0] <= now - seconds:
                used.popleft()
            if len(used) >= count:
                return max(1, math.ceil(used[0] + seconds - now))
            used.append(now)
            if len(self._used) > MAX_CLIENTS:
                for old in sorted(self._used, key=lambda name: self._used[name][-1] if self._used[name] else 0)[:1000]:
                    del self._used[old]
        return None

    def reset(self) -> None:
        with self._lock:
            self._used.clear()


limiter = RateLimiter()


def client_address(request: Request) -> str:
    """The client's address. X-Forwarded-For is used only for the proxies the operator declares,
    because everything before them can be written by the client."""
    try:
        hops = int(os.getenv("FACTSHIELD_PROXY_HOPS", "0"))
    except ValueError:
        hops = 0
    forwarded = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
    if 0 < hops <= len(forwarded):
        return forwarded[-hops]
    return request.client.host if request.client else "unknown"


def limit(name: str, per_client: int, everyone: int, seconds: float = 3600):
    """Build a dependency that allows so many uses per client and in total."""

    def check(request: Request) -> None:
        wait = limiter.check(f"{name}:{client_address(request)}", per_client, seconds)
        wait = wait or limiter.check(f"{name}:*", everyone, seconds)
        if wait:
            raise HTTPException(
                status_code=429, detail="Too many requests. Please wait before trying again.",
                headers={"Retry-After": str(wait)},
            )

    return check


class BodyLimit:
    """Reject large request bodies, including those that do not declare their size."""

    def __init__(self, app, max_bytes: int = MAX_BODY_BYTES):
        self._app, self._max = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self._app(scope, receive, send)
        body = b""
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            body += message.get("body", b"")
            if len(body) > self._max:
                return await JSONResponse({"detail": "The request is too large."}, status_code=413)(scope, receive, send)
            if not message.get("more_body"):
                break
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self._app(scope, replay, send)
