"""Optional accounts: a user name and password that open a workspace from any browser.

Only salted scrypt hashes of passwords and SHA-256 hashes of tokens are stored. The session token goes to the
browser in a cookie that scripts cannot read.

An e-mail address is optional. It is used only to reset a forgotten password, and only after its owner opened a
link that was sent there. Without a mail server, or without an address, a password cannot be reset.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.database import Database, IntegrityError, open_database, shared_database
from app.limits import limit, limiter
from app.mail import Mailer, MailError, is_address, mailer, page_url
from app.origins import check_origin
from app.rag.config import data_dir
from app.workspace import (
    SESSION_PREFIX, USE_SESSION, WORKSPACE_HEADER, require_workspace, session_token, set_session_cookie, signed_out, use_accounts,
)

SESSION_SECONDS = 30 * 86_400
MAX_SESSIONS = 10
RESET_SECONDS, CONFIRM_SECONDS = 30 * 60, 24 * 3600
MIN_PASSWORD, MAX_PASSWORD = 10, 128
_USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,31}")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY, username TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE, salt BLOB NOT NULL,
    password_hash BLOB NOT NULL, owner TEXT NOT NULL UNIQUE, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS account_emails (
    account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE, email TEXT NOT NULL, confirmed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_tokens (
    token_hash TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK (purpose IN ('confirm', 'reset')), email TEXT NOT NULL, expires_at REAL NOT NULL
);
PRAGMA user_version = 1;
"""
# One hash needs about 16 MB, so only two are computed at the same time.
_hashing = threading.BoundedSemaphore(2)


def _hash_password(password: str, salt: bytes) -> bytes:
    with _hashing:
        return hashlib.scrypt(unicodedata.normalize("NFKC", password).encode(), salt=salt, n=2**14, r=8, p=5, dklen=32)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class NameTaken(Exception):
    pass


class AccountStore:
    def __init__(self, database: Database | Path | str = ":memory:", clock: Callable[[], float] = time.time):
        self._clock = clock
        self._db = open_database(database, _SCHEMA)

    def _one(self, sql: str, *values):
        with self._db.transaction() as run:
            return run(sql, values).fetchone()

    def create(self, username: str, password: str, owner: str) -> int:
        """The account takes over the workspace, so work done before signing up is kept."""
        salt = secrets.token_bytes(16)
        password_hash = _hash_password(password, salt)
        try:
            with self._db.transaction() as run:
                return run(
                    "INSERT INTO accounts (username, name_key, salt, password_hash, owner, created_at) VALUES (?, ?, ?, ?, ?, ?) "
                    "RETURNING id",
                    (username, username.casefold(), salt, password_hash, owner, self._clock()),
                ).fetchone()[0]
        except IntegrityError as error:
            raise NameTaken from error

    def check(self, username: str, password: str) -> int | None:
        """Return the account id. An unknown name takes as long as a wrong password."""
        row = self._one("SELECT id, salt, password_hash FROM accounts WHERE name_key = ?", username.casefold())
        given = _hash_password(password, row[1] if row else b"no such account!")
        return row[0] if row and hmac.compare_digest(given, row[2]) else None

    def change_password(self, account_id: int, password: str) -> None:
        """Also ends every session and every link that was sent by e-mail."""
        salt = secrets.token_bytes(16)
        self._set_password(account_id, salt, _hash_password(password, salt))

    def _set_password(self, account_id: int, salt: bytes, password_hash: bytes) -> None:
        with self._db.transaction() as run:
            run("UPDATE accounts SET salt = ?, password_hash = ? WHERE id = ?", (salt, password_hash, account_id))
            run("DELETE FROM sessions WHERE account_id = ?", (account_id,))
            run("DELETE FROM mail_tokens WHERE account_id = ?", (account_id,))

    # Links sent by e-mail

    def start_link(self, account_id: int, purpose: str, email: str) -> str:
        """Return a new single-use token. Earlier links for the same purpose stop working."""
        token, now = secrets.token_urlsafe(32), self._clock()
        with self._db.transaction() as run:
            run("DELETE FROM mail_tokens WHERE expires_at <= ? OR (account_id = ? AND purpose = ?)", (now, account_id, purpose))
            run(
                "INSERT INTO mail_tokens (token_hash, account_id, purpose, email, expires_at) VALUES (?, ?, ?, ?, ?)",
                (_hash_token(token), account_id, purpose, email, now + (RESET_SECONDS if purpose == "reset" else CONFIRM_SECONDS)),
            )
        return token

    def link(self, token: str, purpose: str) -> tuple[int, str, str] | None:
        """Return (account id, user name, e-mail address) without using the link up."""
        return self._one(
            "SELECT accounts.id, username, mail_tokens.email FROM mail_tokens JOIN accounts ON accounts.id = account_id "
            "WHERE token_hash = ? AND purpose = ? AND expires_at > ?", _hash_token(token), purpose, self._clock(),
        )

    def confirm_email(self, token: str) -> bool:
        with self._db.transaction() as run:
            row = self._use_link(run, token, "confirm")
            if row is None:
                return False
            run("DELETE FROM account_emails WHERE account_id = ?", (row[0],))
            run("INSERT INTO account_emails (account_id, email, confirmed_at) VALUES (?, ?, ?)", (row[0], row[1], self._clock()))
            # A link that was sent to the previous address must not open the account any more.
            run("DELETE FROM mail_tokens WHERE account_id = ?", (row[0],))
        return True

    def reset_password(self, token: str, password: str) -> tuple[str, str] | None:
        """Use the link up and set the password in one step. Returns (user name, address), or None if the link is not valid."""
        salt = secrets.token_bytes(16)
        password_hash = _hash_password(password, salt)
        with self._db.transaction() as run:
            row = self._use_link(run, token, "reset")
            if row is None:
                return None
            self._set_password(row[0], salt, password_hash)
            return self.name(row[0]), row[1]

    def _use_link(self, run, token: str, purpose: str):
        """Deleting and checking are one statement, so two requests cannot both use a link."""
        return run(
            "DELETE FROM mail_tokens WHERE token_hash = ? AND purpose = ? AND expires_at > ? RETURNING account_id, email",
            (_hash_token(token), purpose, self._clock()),
        ).fetchone()

    def email(self, account_id: int) -> str | None:
        row = self._one("SELECT email FROM account_emails WHERE account_id = ?", account_id)
        return row[0] if row else None

    def remove_email(self, account_id: int) -> None:
        with self._db.transaction() as run:
            run("DELETE FROM account_emails WHERE account_id = ?", (account_id,))
            run("DELETE FROM mail_tokens WHERE account_id = ?", (account_id,))

    def recovery_address(self, username: str) -> tuple[int, str, str] | None:
        """Return (account id, user name, confirmed address)."""
        return self._one(
            "SELECT accounts.id, username, email FROM accounts JOIN account_emails ON account_id = accounts.id WHERE name_key = ?",
            username.casefold(),
        )

    def start_session(self, account_id: int) -> tuple[str, float]:
        token, now = SESSION_PREFIX + secrets.token_urlsafe(32), self._clock()
        with self._db.transaction() as run:
            run("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            run("INSERT INTO sessions VALUES (?, ?, ?)", (_hash_token(token), account_id, now + SESSION_SECONDS))
            run(
                "DELETE FROM sessions WHERE account_id = ? AND token_hash <> ? AND token_hash NOT IN (SELECT token_hash "
                "FROM sessions WHERE account_id = ? AND token_hash <> ? ORDER BY expires_at DESC, token_hash LIMIT ?)",
                (account_id, _hash_token(token), account_id, _hash_token(token), MAX_SESSIONS - 1),
            )
        return token, now + SESSION_SECONDS

    def session(self, token: str) -> tuple[int, str, str] | None:
        """Return (account id, user name, workspace owner)."""
        return self._one(
            "SELECT accounts.id, username, owner FROM sessions JOIN accounts ON accounts.id = account_id "
            "WHERE token_hash = ? AND expires_at > ?", _hash_token(token), self._clock(),
        )

    def end_session(self, token: str) -> None:
        with self._db.transaction() as run:
            run("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))

    def delete(self, account_id: int) -> None:
        with self._db.transaction() as run:
            run("DELETE FROM accounts WHERE id = ?", (account_id,))

    def name(self, account_id: int) -> str:
        return self._one("SELECT username FROM accounts WHERE id = ?", account_id)[0]

    def owns(self, owner: str) -> bool:
        return self._one("SELECT 1 FROM accounts WHERE owner = ?", owner) is not None

    def list(self) -> list[dict]:
        with self._db.transaction() as run:
            rows = run("SELECT id, username, created_at FROM accounts ORDER BY id").fetchall()
        return [
            {"id": row[0], "username": row[1], "role": "user", "created_at": datetime.fromtimestamp(row[2], timezone.utc).isoformat()}
            for row in rows
        ]


@lru_cache(maxsize=1)
def get_accounts() -> AccountStore:
    return AccountStore(shared_database() or data_dir() / "accounts.db")


# Endpoints

router = APIRouter(prefix="/auth", tags=["accounts"])
_delete_records: list[Callable[[str], None]] = []


def connect(*delete_records: Callable[[str], None]) -> None:
    """Let requests carry a session, and say how to delete the records of a workspace."""
    use_accounts(lambda: get_accounts())
    _delete_records[:] = delete_records


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD)


class PasswordOnly(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD)


class PasswordChange(PasswordOnly):
    new_password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD)


class Session(BaseModel):
    """The token itself is only in the cookie, so that no script of the page can read it."""

    username: str
    expires_at: str


class CurrentUser(BaseModel):
    username: str | None = None


class EmailRequest(PasswordOnly):
    email: str = Field(min_length=3, max_length=254)


class EmailState(BaseModel):
    # Only a confirmed address is shown. None also while a link has been sent but not opened.
    email: str | None = None


class LinkToken(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr = Field(min_length=20, max_length=128)


class ForgottenPassword(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)


class PasswordReset(LinkToken):
    new_password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD)


def _check_new_password(username: str, password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise HTTPException(status_code=422, detail=f"Use a password with at least {MIN_PASSWORD} characters.")
    if username.casefold() in password.casefold() or len(set(password)) < 5:
        raise HTTPException(status_code=422, detail="This password is too easy to guess.")


def _limit_name(username: str) -> None:
    """Guessing one account's password is limited, from however many addresses it comes."""
    wait = limiter.check(f"password:{hashlib.sha256(username.casefold().encode()).hexdigest()}", 20, 3600)
    if wait:
        raise HTTPException(
            status_code=429, detail="Too many attempts for this account. Please wait before trying again.",
            headers={"Retry-After": str(wait)},
        )


def _start(request: Request, response: Response, store: AccountStore, account_id: int, username: str) -> Session:
    token, expires = store.start_session(account_id)
    set_session_cookie(request, response, token, SESSION_SECONDS)
    return Session(username=username, expires_at=datetime.fromtimestamp(expires, timezone.utc).isoformat())


def _signed_in(request: Request, store: AccountStore) -> tuple[int, str, str]:
    found = store.session(session_token(request))
    if found is None:
        raise signed_out(request)
    return found


def _confirm(request: Request, store: AccountStore, password: SecretStr) -> tuple[int, str, str]:
    account = _signed_in(request, store)
    _limit_name(account[1])
    if store.check(account[1], password.get_secret_value()) != account[0]:
        raise HTTPException(status_code=403, detail="The password is not correct.")
    return account


@router.post("/register", response_model=Session, status_code=201, dependencies=[Depends(check_origin), Depends(limit("register", 10, 200))])
def register(
    data: Credentials, request: Request, response: Response, owner: str = Depends(require_workspace), store: AccountStore = Depends(get_accounts)
):
    """Create an account for the current workspace."""
    if request.headers.get(WORKSPACE_HEADER) == USE_SESSION:
        raise HTTPException(status_code=409, detail="You are already signed in.")
    if not _USERNAME.fullmatch(data.username):
        raise HTTPException(
            status_code=422, detail="Use 3 to 32 letters, digits, dots, hyphens or underscores for the user name.",
        )
    password = data.password.get_secret_value()
    _check_new_password(data.username, password)
    try:
        account_id = store.create(data.username, password, owner)
    except NameTaken as error:
        raise HTTPException(status_code=409, detail="This user name is taken.") from error
    return _start(request, response, store, account_id, data.username)


@router.post("/login", response_model=Session, dependencies=[Depends(check_origin), Depends(limit("login", 30, 2000))])
def login(data: Credentials, request: Request, response: Response, store: AccountStore = Depends(get_accounts)):
    _limit_name(data.username)
    account_id = store.check(data.username, data.password.get_secret_value())
    if account_id is None:
        raise HTTPException(status_code=403, detail="The user name or password is not correct.")
    return _start(request, response, store, account_id, store.name(account_id))


@router.post("/logout", status_code=204, dependencies=[Depends(check_origin)])
def logout(request: Request, response: Response, store: AccountStore = Depends(get_accounts)):
    store.end_session(session_token(request))
    if request.headers.get(WORKSPACE_HEADER) == USE_SESSION:
        set_session_cookie(request, response, "", 0)


@router.get("/session", response_model=CurrentUser)
def session(request: Request, response: Response, store: AccountStore = Depends(get_accounts)):
    """Who is signed in, for a page that was just opened. A cookie that is over is removed."""
    found = store.session(session_token(request))
    if found is None and request.headers.get(WORKSPACE_HEADER) == USE_SESSION:
        set_session_cookie(request, response, "", 0)
    return CurrentUser(username=found[1] if found else None)


@router.post("/password", response_model=Session, dependencies=[Depends(check_origin), Depends(limit("login", 30, 2000))])
def change_password(data: PasswordChange, request: Request, response: Response, store: AccountStore = Depends(get_accounts)):
    """Change the password and sign out everywhere else."""
    account_id, username, _ = _confirm(request, store, data.password)
    _check_new_password(username, data.new_password.get_secret_value())
    store.change_password(account_id, data.new_password.get_secret_value())
    return _start(request, response, store, account_id, username)


@router.post("/delete", status_code=204, dependencies=[Depends(check_origin), Depends(limit("login", 30, 2000))])
def delete_account(data: PasswordOnly, request: Request, response: Response, store: AccountStore = Depends(get_accounts)):
    """Delete the account with everything in its workspace."""
    account_id, _, owner = _confirm(request, store, data.password)
    for delete in _delete_records:
        delete(owner)
    store.delete(account_id)
    set_session_cookie(request, response, "", 0)


# A forgotten password


def get_mailer() -> Mailer | None:
    return mailer()


def _need_mailer(sender: Mailer | None = Depends(get_mailer)) -> Mailer:
    if sender is None:
        raise HTTPException(status_code=503, detail="This server cannot send e-mail, so a password cannot be reset here.")
    return sender


def _send(sender: Mailer, to: str, subject: str, text: str) -> None:
    try:
        sender.send(to, subject, text)
    except MailError as error:
        print(f"E-mail not sent: {error}")


def _link(page: str, token: str) -> str:
    # Browsers do not send what follows "#" to any server, so the token is in no log.
    return f"{page_url()}/{page}#token={token}"


@router.get("/email", response_model=EmailState)
def recovery_email(request: Request, store: AccountStore = Depends(get_accounts)):
    return EmailState(email=store.email(_signed_in(request, store)[0]))


@router.post("/email", status_code=202, dependencies=[Depends(check_origin), Depends(limit("email", 5, 200))])
def add_email(
    data: EmailRequest, request: Request, tasks: BackgroundTasks, store: AccountStore = Depends(get_accounts),
    sender: Mailer = Depends(_need_mailer),
):
    """Send a link to the address. It is used only after that link was opened."""
    account_id, username, _ = _confirm(request, store, data.password)
    address = data.email.strip()
    if not is_address(address):
        raise HTTPException(status_code=422, detail="This is not a valid e-mail address.")
    token = store.start_link(account_id, "confirm", address)
    tasks.add_task(
        _send, sender, address, "Confirm your address for FactShield AI",
        f"Someone, probably you, wants to use this address to recover the FactShield AI account {username}.\n\n"
        f"Open this link within 24 hours to confirm it:\n{_link('confirm-email', token)}\n\n"
        "If this was not you, ignore this message. Nothing will be sent here again.\n",
    )
    return {"detail": "Open the link in the message that we sent to this address."}


@router.post("/email/confirm", dependencies=[Depends(check_origin), Depends(limit("mail-link", 30, 1000))])
def confirm_email(data: LinkToken, store: AccountStore = Depends(get_accounts)):
    if not store.confirm_email(data.token.get_secret_value()):
        raise HTTPException(status_code=400, detail=_BAD_LINK)
    return {"detail": "Your address is confirmed."}


@router.post("/email/remove", status_code=204, dependencies=[Depends(check_origin), Depends(limit("login", 30, 2000))])
def remove_email(data: PasswordOnly, request: Request, store: AccountStore = Depends(get_accounts)):
    store.remove_email(_confirm(request, store, data.password)[0])


_BAD_LINK = "This link is not valid any more. It may have been used, or it is too old. Please ask for a new one."


def _send_reset_link(store: AccountStore, sender: Mailer, username: str) -> None:
    found = store.recovery_address(username)
    if found is None:
        return
    account_id, name, address = found
    token = store.start_link(account_id, "reset", address)
    _send(
        sender, address, "Reset your FactShield AI password",
        f"Someone, probably you, asked for a new password for the FactShield AI account {name}.\n\n"
        f"Open this link within {RESET_SECONDS // 60} minutes to choose one. It works once:\n{_link('reset-password', token)}\n\n"
        "If this was not you, ignore this message. Your password stays as it is.\n",
    )


@router.post("/forgot", status_code=202, dependencies=[Depends(check_origin), Depends(limit("forgot", 10, 200))])
def forgot_password(
    data: ForgottenPassword, tasks: BackgroundTasks, store: AccountStore = Depends(get_accounts),
    sender: Mailer = Depends(_need_mailer),
):
    """The reply is the same, and equally fast, whether or not there is such an account or address."""
    wait = limiter.check(f"forgot:{hashlib.sha256(data.username.casefold().encode()).hexdigest()}", 3, 3600)
    if wait:
        raise HTTPException(
            status_code=429, detail="Too many requests for this name. Please wait before trying again.", headers={"Retry-After": str(wait)},
        )
    tasks.add_task(_send_reset_link, store, sender, data.username)
    return {"detail": "If this account has a confirmed e-mail address, a link is on its way."}


@router.post("/reset", status_code=204, dependencies=[Depends(check_origin), Depends(limit("mail-link", 30, 1000))])
def reset_password(
    data: PasswordReset, tasks: BackgroundTasks, store: AccountStore = Depends(get_accounts), sender: Mailer | None = Depends(get_mailer),
):
    """Set a new password and sign out everywhere. The visitor then signs in with it."""
    token, password = data.token.get_secret_value(), data.new_password.get_secret_value()
    found = store.link(token, "reset")
    if found is None:
        raise HTTPException(status_code=400, detail=_BAD_LINK)
    _check_new_password(found[1], password)  # a refused password does not use the link up
    done = store.reset_password(token, password)
    if done is None:
        raise HTTPException(status_code=400, detail=_BAD_LINK)
    if sender:
        tasks.add_task(
            _send, sender, done[1], "Your FactShield AI password was changed",
            f"The password of the FactShield AI account {done[0]} was changed, and all browsers were signed out.\n\n"
            "If this was not you, reset the password again and check who can read your e-mail.\n",
        )
