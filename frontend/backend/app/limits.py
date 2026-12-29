"""Request limits: body size, and how often a client may use the expensive endpoints.

Counts are kept in memory, so they apply per server process and restart with it. The server must therefore
run as one process, which refuse_several_processes() checks.
"""

from __future__ import annotations

import math
import os
import re
import sys
import threading
import time
from collections import deque
from ipaddress import ip_address
from typing import Callable, Mapping, Sequence

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse

from app.proxy import CLIENT_HEADER, proxy_secret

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
    because everything before them can be written by the client. Behind the website's own proxy
    app/proxy.py has already checked the secret, so its header can be believed."""
    if proxy_secret():
        try:
            return str(ip_address(request.headers.get(CLIENT_HEADER, "").strip()))
        except ValueError:
            return "unknown"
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


def requested_processes(arguments: Sequence[str], environment: Mapping[str, str]) -> int:
    """How many worker processes uvicorn or gunicorn was asked to start. An option wins over the variable."""
    for number, argument in enumerate(arguments):
        found = re.fullmatch(r"(?:--workers|-w)=?(\d*)", argument)
        if found:
            value = found[1] or "".join(arguments[number + 1:number + 2])
            return int(value) if value.isdigit() else 1
    value = environment.get("WEB_CONCURRENCY", "").strip()
    return int(value) if value.isdigit() else 1


def refuse_several_processes(strict: bool) -> None:
    """Request limits, publisher pauses and the older history live in the memory of one process."""
    count = requested_processes(sys.argv, os.environ)
    if count > 1:
        message = f"FactShield supports one server process, but {count} were requested. Start it with --workers 1."
        if strict:
            raise RuntimeError(message)
        print(f"WARNING: {message}")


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
