"""Check the settings of a server before it goes online, without ever showing their values.

    venv/bin/python -m app.settings_check                # this computer as it is
    venv/bin/python -m app.settings_check --production   # would these settings do for a public server?

A server with FACTSHIELD_PRODUCTION=true refuses to start while one of the errors below exists.
Nothing is contacted: a setting that looks right here can still be wrong.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

from app.limits import requested_processes
from app.mail import LOCAL as _LOCAL, is_address, is_page_url, mailer, page_url
from app.proxy import MIN_SECRET

ERROR, WARNING = "ERROR", "WARNING"
_ON, _OFF = {"1", "true", "yes", "on"}, {"", "0", "false", "no", "off"}
SETTINGS = (
    "FACTSHIELD_PRODUCTION", "GEMINI_API_KEY", "DATABASE_URL", "FACTSHIELD_RAG_ENABLED", "FACTSHIELD_RAG_DATA",
    "FACTSHIELD_ALLOWED_ORIGINS", "FACTSHIELD_ADMIN_KEY", "FACTSHIELD_PROXY_HOPS", "FACTSHIELD_PROXY_SECRET", "FACTSHIELD_OLLAMA_URL",
    "FACTSHIELD_OLLAMA_TOKEN", "FACTSHIELD_EMBEDDING_API", "FACTSHIELD_EMBEDDING_DIMENSIONS", "FACTSHIELD_RERANKER_DIR",
    "FACTSHIELD_PAGE_URL", "FACTSHIELD_BREVO_API_KEY", "FACTSHIELD_SMTP_HOST", "FACTSHIELD_SMTP_PORT", "FACTSHIELD_SMTP_USER", "FACTSHIELD_SMTP_PASSWORD", "FACTSHIELD_MAIL_FROM", "FACTSHIELD_GEMINI_TIMEOUT", "WEB_CONCURRENCY",
)


@dataclass(frozen=True)
class Problem:
    level: str
    setting: str
    text: str


def _parts(url: str):
    """The parts of an address, or None if it is not one."""
    try:
        parts = urlsplit(url)
        parts.port
    except ValueError:
        return None
    return parts if parts.hostname else None


def _is_page_origin(origin: str) -> bool:
    """https://www.example.org, with nothing after it: browsers compare the whole text."""
    parts = _parts(origin)
    return bool(parts) and "*" not in origin and origin == f"https://{parts.netloc}" \
        and "@" not in parts.netloc and parts.hostname not in _LOCAL


def is_production(environment: Mapping[str, str]) -> bool:
    # A typing mistake must not switch the protection off, so everything unknown counts as on.
    return environment.get("FACTSHIELD_PRODUCTION", "").strip().lower() not in _OFF


def find_problems(environment: Mapping[str, str], processes: int = 1) -> list[Problem]:
    """What a public server must not start with (ERROR), and what its operator should know (WARNING)."""
    found: list[Problem] = []

    def value(name: str) -> str:
        return environment.get(name, "").strip()

    def error(name: str, text: str) -> None:
        found.append(Problem(ERROR, name, text))

    def warn(name: str, text: str) -> None:
        found.append(Problem(WARNING, name, text))

    if value("FACTSHIELD_PRODUCTION").lower() not in _ON | _OFF:
        error("FACTSHIELD_PRODUCTION", "must be true or false")
    origins = [origin.strip() for origin in value("FACTSHIELD_ALLOWED_ORIGINS").split(",") if origin.strip()]
    if not origins or not all(map(_is_page_origin, origins)):
        error("FACTSHIELD_ALLOWED_ORIGINS", "must name the page address, such as https://www.example.org, without * and without a path")
    if len(environment.get("FACTSHIELD_ADMIN_KEY", "")) < 16:
        error("FACTSHIELD_ADMIN_KEY", "needs at least 16 random characters. Without it everyone can read the old history")

    database = value("DATABASE_URL")
    if database:
        parts = _parts(database)
        if parts is None or parts.scheme not in {"postgres", "postgresql"}:
            error("DATABASE_URL", "must start with postgresql:// and name a server")
        elif parts.hostname not in _LOCAL and not any(f"sslmode={mode}" in parts.query for mode in ("require", "verify-ca", "verify-full")):
            warn("DATABASE_URL", "does not ask for encryption. Add sslmode=require unless the network is private")
    elif not value("FACTSHIELD_RAG_DATA"):
        error("DATABASE_URL", "or FACTSHIELD_RAG_DATA on a persistent disk is needed. Otherwise accounts and investigations are lost at a restart")
    else:
        folder = Path(value("FACTSHIELD_RAG_DATA"))
        if not folder.is_dir() or not os.access(folder, os.W_OK):
            error("FACTSHIELD_RAG_DATA", "must be an existing folder that the server may write to")
        warn("FACTSHIELD_RAG_DATA", "must be on a persistent disk, which cannot be checked here")

    embeddings, rag = value("FACTSHIELD_OLLAMA_URL"), value("FACTSHIELD_RAG_ENABLED").lower() in _ON
    parts = _parts(embeddings) if embeddings else None
    if embeddings and (parts is None or parts.scheme not in {"http", "https"}):
        error("FACTSHIELD_OLLAMA_URL", "is not a web address")
    elif parts and parts.hostname not in _LOCAL:
        if parts.scheme != "https":
            error("FACTSHIELD_OLLAMA_URL", "must use https, because visitors' claims are sent there")
        if not value("FACTSHIELD_OLLAMA_TOKEN"):
            warn("FACTSHIELD_OLLAMA_TOKEN", "is missing. Without a token anyone who finds the embedding server can use it")
    elif not embeddings and rag:
        warn("FACTSHIELD_OLLAMA_URL", "is missing. Without an embedding server the search uses keywords only")

    if value("FACTSHIELD_EMBEDDING_API").lower() not in {"", "ollama", "openai"}:
        error("FACTSHIELD_EMBEDDING_API", "must be ollama or openai")
    size = value("FACTSHIELD_EMBEDDING_DIMENSIONS")
    if size and not (size.isascii() and size.isdigit() and int(size) > 0):
        error("FACTSHIELD_EMBEDDING_DIMENSIONS", "must be a whole number above 0")

    smtp, brevo = value("FACTSHIELD_SMTP_HOST"), value("FACTSHIELD_BREVO_API_KEY")
    if smtp and brevo:
        error("FACTSHIELD_BREVO_API_KEY", "and FACTSHIELD_SMTP_HOST are both set. Choose one way to send e-mail")
    if not smtp and not brevo:
        warn("FACTSHIELD_BREVO_API_KEY", "and FACTSHIELD_SMTP_HOST are missing. A forgotten password cannot be reset")
    else:
        if not is_address(value("FACTSHIELD_MAIL_FROM")):
            error("FACTSHIELD_MAIL_FROM", "must be the e-mail address that messages come from")
        if not is_page_url(page_url(environment)) or not page_url(environment).startswith("https://"):
            error("FACTSHIELD_PAGE_URL", "must be the https address of the website, for the links in e-mails")
        elif origins and all(map(_is_page_origin, origins)) and "/".join(page_url(environment).split("/")[:3]) not in origins:
            error("FACTSHIELD_PAGE_URL", "must be one of the addresses in FACTSHIELD_ALLOWED_ORIGINS")
        elif is_address(value("FACTSHIELD_MAIL_FROM")) and not brevo and mailer(environment) is None:
            error("FACTSHIELD_SMTP_PORT", "must be a port number, usually 587 or 465")
        if smtp and (not value("FACTSHIELD_SMTP_USER") or not value("FACTSHIELD_SMTP_PASSWORD")):
            warn("FACTSHIELD_SMTP_USER", "or its password is missing. Most mail servers need both")

    if processes > 1:
        error("WEB_CONCURRENCY", "or --workers asks for several processes. Only one is supported")
    secret = value("FACTSHIELD_PROXY_SECRET")
    if secret and (len(secret) < MIN_SECRET or not re.fullmatch(r"[!-~]+", secret)):
        error("FACTSHIELD_PROXY_SECRET", f"needs at least {MIN_SECRET} random letters and digits, the same as in the Vercel project")
    hops = value("FACTSHIELD_PROXY_HOPS")
    if hops and not (hops.isascii() and hops.isdigit()):
        error("FACTSHIELD_PROXY_HOPS", "must be a whole number")
    elif not int(hops or 0) and not secret:
        warn("FACTSHIELD_PROXY_HOPS", "is 0. Behind a proxy all visitors then share one request limit")
    if not value("GEMINI_API_KEY"):
        warn("GEMINI_API_KEY", "is missing. There will be no verdicts, answers, comparisons or summaries")
    if value("FACTSHIELD_RERANKER_DIR"):
        warn("FACTSHIELD_RERANKER_DIR", "is set. The optional reranking needs about 175 MB more memory")
    return found


def refuse_unsafe_settings(environment: Mapping[str, str], processes: int = 1) -> None:
    """Stop a public server that is set up unsafely. Without FACTSHIELD_PRODUCTION nothing changes."""
    if not is_production(environment):
        return
    problems = find_problems(environment, processes)
    for problem in problems:
        if problem.level == WARNING:
            print(f"WARNING: {problem.setting} {problem.text}.")
    errors = [f"{problem.setting} {problem.text}" for problem in problems if problem.level == ERROR]
    if errors:
        raise RuntimeError("FACTSHIELD_PRODUCTION is on, but the settings are not safe: " + "; ".join(errors) + ".")


def main(arguments: list[str], environment: Mapping[str, str]) -> int:
    if arguments not in ([], ["--production"]):
        print("Use no argument, or: --production")
        return 2
    print("Settings (only whether they are set, never their values):")
    for name in SETTINGS:
        print(f"  {name:28} {'set' if environment.get(name, '').strip() else 'not set'}")
    if not arguments and not is_production(environment):
        print("\nLocal use: none of these is required. Add --production to check them for a public server.")
        return 0
    problems = find_problems(environment, requested_processes([], environment))
    print()
    for problem in problems:
        print(f"{problem.level}: {problem.setting} {problem.text}.")
    errors = sum(problem.level == ERROR for problem in problems)
    print(f"\n{errors} errors, {len(problems) - errors} warnings. Nothing was contacted, so this does not show that a service works.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
