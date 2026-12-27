"""A backend that only the website's own proxy may use, see frontend/api/proxy.js.

On a plain *.vercel.app address the pages and the API must share one host name, or the browser does not keep
the sign-in cookie. The website then passes /api on to this server. FACTSHIELD_PROXY_SECRET is known to both. Without
it a visitor could go around the website and invent a new address for each request, and so escape the limits.
"""

from __future__ import annotations

import os
from hmac import compare_digest

from starlette.responses import JSONResponse

PROXY_HEADER, CLIENT_HEADER = "x-factshield-proxy", "x-factshield-client"
MIN_SECRET = 32


def proxy_secret() -> str:
    return os.getenv("FACTSHIELD_PROXY_SECRET", "").strip()


class ProxyOnly:
    """Refuses every request without the secret. /health stays open, because the host itself asks for it."""

    def __init__(self, app):
        self._app = app

    async def __call__(self, scope, receive, send):
        secret = proxy_secret()
        if secret and scope["type"] in {"http", "websocket"} and scope["path"] != "/health":
            sent = [value for name, value in scope["headers"] if name == PROXY_HEADER.encode()]
            if len(sent) != 1 or not compare_digest(sent[0], secret.encode()):
                if scope["type"] == "websocket":
                    return await send({"type": "websocket.close", "code": 1008})
                return await JSONResponse({"detail": "Please use the website."}, status_code=403)(scope, receive, send)
        await self._app(scope, receive, send)
