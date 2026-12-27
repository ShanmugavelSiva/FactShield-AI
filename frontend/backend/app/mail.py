"""Sending the few e-mails that accounts need. Off until the operator names a mail server.

There are two ways: any provider with SMTP, or Brevo over https, for hosts that block the SMTP ports, as
Render does on its free plan. Addresses, links and passwords are never written to the log.
"""

from __future__ import annotations

import html
import os
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Mapping, Protocol
from urllib.parse import urlsplit

import requests

LOCAL = {"127.0.0.1", "::1", "localhost"}
# Not every valid address, but nothing that could add a header or a second recipient.
_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}")


class MailError(Exception):
    """The message was not accepted. It says only which kind of error it was."""


class Mailer(Protocol):
    def send(self, to: str, subject: str, text: str) -> None: ...


def is_address(value: str) -> bool:
    return len(value) <= 254 and bool(_ADDRESS.fullmatch(value))


@dataclass(frozen=True)
class SmtpMailer:
    host: str
    port: int
    sender: str
    user: str = ""
    password: str = ""
    timeout: float = 10

    def send(self, to: str, subject: str, text: str) -> None:
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = self.sender, to, subject
        # Stops out-of-office replies.
        message["Auto-Submitted"] = "auto-generated"
        message.set_content(text)
        try:
            if self.port == 465:
                server = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=ssl.create_default_context())
            else:
                server = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
            with server:
                if self.port != 465 and self.host not in LOCAL:
                    # Fails if the server offers no encryption. A link in plain text could be read on the way.
                    server.starttls(context=ssl.create_default_context())
                if self.user:
                    server.login(self.user, self.password)
                server.send_message(message)
        except (OSError, smtplib.SMTPException) as error:
            raise MailError(type(error).__name__) from None


@dataclass(frozen=True)
class BrevoMailer:
    """https://developers.brevo.com/reference/sendtransacemail"""

    api_key: str = field(repr=False)
    sender: str
    timeout: float = 10
    url: str = "https://api.brevo.com/v3/smtp/email"

    def send(self, to: str, subject: str, text: str) -> None:
        message = {
            "sender": {"email": self.sender, "name": "FactShield AI"}, "to": [{"email": to}], "subject": subject, "textContent": text,
            # Brevo asks for HTML. The address stays plain text: a real link could be replaced by one that counts clicks.
            "htmlContent": f'<div style="white-space: pre-wrap">{html.escape(text)}</div>', "headers": {"Auto-Submitted": "auto-generated"},
        }
        try:
            # Not repeated: after a lost answer the visitor would get two messages, and the first link would be dead.
            reply = requests.post(
                self.url, json=message, headers={"api-key": self.api_key, "Accept": "application/json"},
                timeout=self.timeout, allow_redirects=False,
            )
        except (requests.RequestException, UnicodeError) as error:
            raise MailError(type(error).__name__) from None
        if reply.status_code != 201:
            raise MailError(f"Brevo answered with status {reply.status_code}")


def page_url(environment: Mapping[str, str] = os.environ) -> str:
    """The address of the website, for links in e-mails. It is never taken from a request."""
    return environment.get("FACTSHIELD_PAGE_URL", "").strip().rstrip("/")


def is_page_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if not parts.hostname or parts.username or parts.query or parts.fragment:
        return False
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOCAL)


def mailer(environment: Mapping[str, str] = os.environ) -> Mailer | None:
    """None if the mail settings are missing or cannot work."""
    value = lambda name: environment.get(name, "").strip()  # noqa: E731
    port = value("FACTSHIELD_SMTP_PORT") or "587"
    if not is_address(value("FACTSHIELD_MAIL_FROM")) or not is_page_url(page_url(environment)):
        return None
    if value("FACTSHIELD_BREVO_API_KEY"):
        return None if value("FACTSHIELD_SMTP_HOST") else BrevoMailer(value("FACTSHIELD_BREVO_API_KEY"), value("FACTSHIELD_MAIL_FROM"))
    if not value("FACTSHIELD_SMTP_HOST"):
        return None
    if not (port.isascii() and port.isdigit() and 0 < int(port) < 65536):
        return None
    return SmtpMailer(
        value("FACTSHIELD_SMTP_HOST"), int(port), value("FACTSHIELD_MAIL_FROM"), value("FACTSHIELD_SMTP_USER"),
        environment.get("FACTSHIELD_SMTP_PASSWORD", ""),
    )
