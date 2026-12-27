"""Security headers for every reply of the API. The pages get theirs from vercel.json and vite.config.js."""

from __future__ import annotations

import os

from starlette.datastructures import MutableHeaders

from app.settings_check import is_production

HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    # Replies hold private records, which must not stay in a browser or proxy cache.
    "Cache-Control": "no-store",
}

# Only for a public server: on a private computer it would lock the browser out of http://localhost.
HTTPS_ONLY = {"Strict-Transport-Security": "max-age=31536000"}


class SecurityHeaders:
    def __init__(self, app):
        self._app = app
        self._headers = HEADERS | (HTTPS_ONLY if is_production(os.environ) else {})

    async def __call__(self, scope, receive, send):
        async def add(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self._headers.items():
                    headers.setdefault(name, value)
            await send(message)

        await self._app(scope, receive, add if scope["type"] == "http" else send)
