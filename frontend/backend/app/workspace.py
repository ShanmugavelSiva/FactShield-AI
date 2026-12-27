"""Private workspaces: who may see a record.

The browser creates a random key and sends it with every request. Only its SHA-256 is stored, so
the database does not reveal the keys. Whoever has the key has the workspace, like a private link.

With an account, the session is in a cookie that scripts cannot read, and the old key stops working. The
header must then say "session": a cookie alone, which browsers add by themselves, never opens anything.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from typing import Callable

from fastapi import HTTPException, Request, Response

from app.origins import check_origin
from app.settings_check import is_production

WORKSPACE_HEADER = "X-Workspace-Key"
ADMIN_HEADER = "X-Admin-Key"
SESSION_PREFIX = "fs-session-"
# What the page sends instead of a key while it is signed in.
USE_SESSION = "session"
SIGNED_OUT = "You are signed out. Please sign in again."
_LOCAL = {"localhost", "127.0.0.1", "::1"}
_KEY = re.compile(r"[A-Za-z0-9_-]{32,128}")
# Set by app.accounts when accounts are switched on.
_accounts: Callable | None = None


def use_accounts(get_store: Callable | None) -> None:
    global _accounts
    _accounts = get_store


def _is_secure(request: Request) -> bool:
    """Only a browser on this computer may get the cookie without https."""
    return is_production(os.environ) or request.url.scheme == "https" or request.url.hostname not in _LOCAL


def _cookie_name(secure: bool) -> str:
    # Browsers accept __Host- only with Secure, for this one host and for all paths, so no subdomain can plant it.
    return "__Host-factshield_session" if secure else "factshield_session"


def set_session_cookie(request: Request, response: Response, token: str, seconds: int) -> None:
    """An empty token with 0 seconds deletes the cookie."""
    secure = _is_secure(request)
    response.set_cookie(_cookie_name(secure), token, max_age=seconds, path="/", secure=secure, httponly=True, samesite="strict")


def signed_out(request: Request) -> HTTPException:
    """The answer to a session that is over. It also removes the cookie, which the page cannot do."""
    response = Response()
    set_session_cookie(request, response, "", 0)
    return HTTPException(status_code=401, detail=SIGNED_OUT, headers={"Set-Cookie": response.headers["set-cookie"]})


def session_token(request: Request) -> str:
    """The session token, if the page asks to use its session and is allowed to."""
    if request.headers.get(WORKSPACE_HEADER) != USE_SESSION:
        return ""
    check_origin(request)
    token = request.cookies.get(_cookie_name(_is_secure(request)), "")
    return token if token.startswith(SESSION_PREFIX) and _KEY.fullmatch(token) else ""


def workspace_owner(request: Request) -> str | None:
    """Return the owner id for this request, or None if it carries no key."""
    key = request.headers.get(WORKSPACE_HEADER)
    if key is None:
        return None
    store = _accounts() if _accounts else None
    if key == USE_SESSION:
        token = session_token(request)
        found = store.session(token) if store and token else None
        if found is None:
            raise signed_out(request)
        return found[2]
    if key.startswith(SESSION_PREFIX):
        # Older pages kept the token where scripts could read it. It is not accepted from there any more.
        raise HTTPException(status_code=401, detail=SIGNED_OUT)
    if not _KEY.fullmatch(key):
        raise HTTPException(status_code=400, detail="The workspace key is not valid.")
    owner = hashlib.sha256(key.encode()).hexdigest()
    if store and store.owns(owner):
        raise HTTPException(status_code=401, detail="This workspace belongs to an account. Please sign in.")
    return owner


def require_workspace(request: Request) -> str:
    owner = workspace_owner(request)
    if owner is None:
        raise HTTPException(status_code=401, detail="A workspace key is required.")
    return owner


def sees_old_records(request: Request) -> bool:
    """Records from before workspaces existed belong to nobody. Once the server has an admin key,
    only the admin sees them. Without one, as on a private computer, they stay visible."""
    return len(os.getenv("FACTSHIELD_ADMIN_KEY", "")) < 16 or _has_admin_key(request)


def visible_to(record: dict, owner: str | None, old_records: bool = True) -> bool:
    return record["owner"] == owner if record.get("owner") else old_records


def without_owner(record: dict) -> dict:
    return {key: value for key, value in record.items() if key != "owner"}


def _has_admin_key(request: Request) -> bool:
    sent = request.headers.get(ADMIN_HEADER, "").encode()
    return hmac.compare_digest(sent, os.getenv("FACTSHIELD_ADMIN_KEY", "").encode())


def require_admin(request: Request) -> None:
    """Admin pages are closed unless the server has an admin key and the request sends it."""
    if len(os.getenv("FACTSHIELD_ADMIN_KEY", "")) < 16:
        raise HTTPException(status_code=403, detail="Admin access is not configured on this server.")
    if not _has_admin_key(request):
        raise HTTPException(status_code=403, detail="The admin key is not correct.")
