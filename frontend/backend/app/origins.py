"""Which web pages may use this API, and which may use it as a signed-in visitor.

FACTSHIELD_ALLOWED_ORIGINS names the pages. Without it every page may call the API without a session, as
before, but only a page on this computer may send or receive the session cookie.
"""

from __future__ import annotations

import os
import re
from typing import Mapping

from fastapi import HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

_LOCAL_PAGE = re.compile(r"http://(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?")


def allowed_origins(environment: Mapping[str, str] = os.environ) -> list[str]:
    return [origin.strip() for origin in environment.get("FACTSHIELD_ALLOWED_ORIGINS", "").split(",") if origin.strip()]


def is_trusted(origin: str, environment: Mapping[str, str] = os.environ) -> bool:
    """May this page act for a signed-in visitor? A "*" never allows that."""
    named = [item for item in allowed_origins(environment) if item != "*"]
    return origin in named if named else bool(_LOCAL_PAGE.fullmatch(origin))


def check_origin(request: Request) -> None:
    """Refuse a change that another site started. Programs without a browser send no Origin."""
    origin = request.headers.get("origin")
    if origin is not None and not is_trusted(origin):
        raise HTTPException(status_code=403, detail="This page may not use accounts on this server.")


class Cors:
    """Cookies only for trusted pages. Every other page gets the public rules, which browsers never combine with cookies."""

    def __init__(self, app):
        shared = {"allow_methods": ["*"], "allow_headers": ["*"], "expose_headers": ["Retry-After"]}
        named = [origin for origin in allowed_origins() if origin != "*"]
        self._trusted = CORSMiddleware(
            app, allow_origins=named, allow_origin_regex=None if named else _LOCAL_PAGE.pattern, allow_credentials=True, **shared
        )
        is_public = not named or "*" in allowed_origins()
        self._others = CORSMiddleware(app, allow_origins=["*"], allow_credentials=False, **shared) if is_public else self._trusted

    async def __call__(self, scope, receive, send):
        origin = next((value.decode("latin-1") for name, value in scope.get("headers", []) if name == b"origin"), "")
        await (self._trusted if is_trusted(origin) else self._others)(scope, receive, send)
