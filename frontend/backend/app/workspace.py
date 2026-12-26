"""Private workspaces: who may see a record, without accounts.

The browser creates a random key and sends it with every request. Only its SHA-256 is stored, so
the database does not reveal the keys. Whoever has the key has the workspace, like a private link.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re

from fastapi import HTTPException, Request

WORKSPACE_HEADER = "X-Workspace-Key"
ADMIN_HEADER = "X-Admin-Key"
_KEY = re.compile(r"[A-Za-z0-9_-]{32,128}")


def workspace_owner(request: Request) -> str | None:
    """Return the owner id for this request, or None if it carries no key."""
    key = request.headers.get(WORKSPACE_HEADER)
    if key is None:
        return None
    if not _KEY.fullmatch(key):
        raise HTTPException(status_code=400, detail="The workspace key is not valid.")
    return hashlib.sha256(key.encode()).hexdigest()


def require_workspace(request: Request) -> str:
    owner = workspace_owner(request)
    if owner is None:
        raise HTTPException(status_code=401, detail="A workspace key is required.")
    return owner


def visible_to(record: dict, owner: str | None) -> bool:
    """Records from before workspaces existed have no owner and stay visible, as they always were."""
    return record.get("owner") in (None, owner)


def without_owner(record: dict) -> dict:
    return {key: value for key, value in record.items() if key != "owner"}


def require_admin(request: Request) -> None:
    """Admin pages are closed unless the server has an admin key and the request sends it."""
    expected = os.getenv("FACTSHIELD_ADMIN_KEY", "")
    if len(expected) < 16:
        raise HTTPException(status_code=403, detail="Admin access is not configured on this server.")
    if not hmac.compare_digest(request.headers.get(ADMIN_HEADER, "").encode(), expected.encode()):
        raise HTTPException(status_code=403, detail="The admin key is not correct.")
