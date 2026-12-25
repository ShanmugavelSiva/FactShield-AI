"""HTTP client for untrusted URLs.

Each request resolves the host once, rejects it unless every address is public, and connects
to exactly the address that was checked, so a second DNS answer cannot redirect it to a
private network. Every redirect goes through the same checks. Environment proxies are ignored.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import SplitResult, urljoin, urlsplit

import certifi
from requests.utils import requote_uri
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.exceptions import ConnectTimeoutError, HTTPError, ReadTimeoutError

from app.rag.config import FetchLimits
from app.rag.models import FailureReason
from app.retry_after import retry_after_seconds

USER_AGENT = "Mozilla/5.0 (compatible; FactShieldAI/2.0)"
ROBOTS_NAME = "factshieldai"
HTML_TYPES = ("text/html", "application/xhtml+xml")
REDIRECTS = {301, 302, 303, 307, 308}
MAX_HOSTS = 500
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class FetchError(Exception):
    def __init__(self, reason: FailureReason, status: int | None = None, retry_after: float | None = None):
        super().__init__(reason.value)
        self.reason = reason
        self.status = status
        self.retry_after = retry_after


@dataclass
class Response:
    url: str
    status: int
    headers: dict[str, str]
    body: bytes = b""

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()


def normalize_url(url: str) -> str:
    """Return a cleaned http(s) URL, or raise FetchError."""
    url = str(url or "").strip()
    if re.search(r"[\x00-\x20\x7f\\]", url):
        raise FetchError(FailureReason.INVALID_URL)
    try:
        parts = urlsplit(url)
        port = parts.port
        host = (parts.hostname or "").rstrip(".")
        if ":" not in host:
            host = host.encode("idna").decode("ascii").lower()
    except ValueError as error:
        raise FetchError(FailureReason.INVALID_URL) from error
    if parts.scheme.lower() not in {"http", "https"} or not host:
        raise FetchError(FailureReason.INVALID_URL)
    default_port = 443 if parts.scheme.lower() == "https" else 80
    # Other ports and embedded credentials have no place in a public article link.
    if port not in {None, default_port} or "@" in parts.netloc:
        raise FetchError(FailureReason.UNSAFE_URL)
    netloc = f"[{host}]" if ":" in host else host
    return requote_uri(SplitResult(parts.scheme.lower(), netloc, parts.path or "/", parts.query, "").geturl())


def host_of(url: str) -> str:
    return urlsplit(url).hostname or ""


def is_public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value.split("%")[0])
    except ValueError:
        return False
    if address.version == 6:
        # These formats carry an IPv4 address that the network may deliver to.
        embedded = address.ipv4_mapped or address.sixtofour
        if address in _NAT64:
            embedded = ipaddress.ip_address(int(address) & 0xFFFFFFFF)
        if embedded:
            return is_public_address(str(embedded))
        if address.teredo or address.is_site_local:
            return False
    return address.is_global and not address.is_multicast and not address.is_reserved


def system_resolve(host: str) -> list[str]:
    return [item[4][0] for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]


def pinned_transport(
    method: str, url: str, address: str, headers: dict, body: bytes | None, max_bytes: int, limits: FetchLimits
) -> Response:
    """Send one request to `address`, verifying the TLS certificate against the URL's host."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    timeout = {"timeout": limits.connect_timeout}
    if parts.scheme == "https":
        connection = HTTPSConnection(
            address, 443, server_hostname=host, assert_hostname=host,
            cert_reqs="CERT_REQUIRED", ca_certs=certifi.where(), **timeout,
        )
    else:
        connection = HTTPConnection(address, parts.port or 80, **timeout)
    expired = threading.Event()
    watchdog = None
    try:
        connection.connect()
        sock = connection.sock
        # urllib3 applies connection.timeout again before it reads the reply.
        connection.timeout = limits.read_timeout
        sock.settimeout(limits.read_timeout)

        def stop():
            expired.set()
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        watchdog = threading.Timer(limits.total_timeout, stop)
        watchdog.daemon = True
        watchdog.start()
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        connection.request(
            method, target, body=body, preload_content=False,
            headers={"Host": parts.netloc, "Accept-Encoding": "gzip", "Connection": "close", **headers},
        )
        raw = connection.getresponse()
        response = Response(url, raw.status, {key.lower(): value for key, value in raw.headers.items()})
        if raw.status == 200:
            length = response.headers.get("content-length", "")
            if length.isdigit() and int(length) > max_bytes:
                raise FetchError(FailureReason.TOO_LARGE, raw.status)
            content = bytearray()
            # Sizes are counted after decompression, so a small compressed body cannot expand unchecked.
            while chunk := raw.read1(65_536, decode_content=True):
                content += chunk
                if len(content) > max_bytes:
                    raise FetchError(FailureReason.TOO_LARGE, raw.status)
            response.body = bytes(content)
        if expired.is_set():
            raise FetchError(FailureReason.TIMEOUT)
        return response
    except FetchError:
        raise
    except (TimeoutError, ConnectTimeoutError, ReadTimeoutError) as error:
        raise FetchError(FailureReason.TIMEOUT) from error
    except (HTTPError, OSError, ValueError) as error:
        raise FetchError(FailureReason.TIMEOUT if expired.is_set() else FailureReason.CONNECTION_FAILED) from error
    except Exception as error:  # http.client raises its own family of protocol errors
        raise FetchError(FailureReason.TIMEOUT if expired.is_set() else FailureReason.CONNECTION_FAILED) from error
    finally:
        if watchdog:
            watchdog.cancel()
        connection.close()


@dataclass
class _Host:
    lock: threading.Lock = field(default_factory=threading.Lock)
    last_request: float = float("-inf")
    cooldown_until: float = float("-inf")


class SafeClient:
    """Polite access to public pages: one request at a time per host, spaced, with cooldowns."""

    def __init__(
        self,
        limits: FetchLimits = FetchLimits(),
        transport: Callable[..., Response] = pinned_transport,
        resolve: Callable[[str], list[str]] = system_resolve,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.limits = limits
        self._transport, self._resolve, self._sleep, self._clock = transport, resolve, sleep, clock
        self._hosts: OrderedDict[str, _Host] = OrderedDict()
        self._robots: OrderedDict[str, tuple[float, list[tuple[bool, str]] | None]] = OrderedDict()
        self._guard = threading.Lock()

    def _host(self, host: str) -> _Host:
        with self._guard:
            state = self._hosts.setdefault(host, _Host())
            self._hosts.move_to_end(host)
            if len(self._hosts) > MAX_HOSTS:
                now = self._clock()
                idle = next((
                    name for name, item in self._hosts.items()
                    if item is not state and item.cooldown_until <= now and not item.lock.locked()
                ), None)
                if idle:
                    del self._hosts[idle]
            return state

    def _public_addresses(self, host: str) -> list[str]:
        try:
            addresses = list(dict.fromkeys(self._resolve(host)))
        except (OSError, UnicodeError) as error:
            raise FetchError(FailureReason.DNS_FAILED) from error
        if not addresses:
            raise FetchError(FailureReason.DNS_FAILED)
        # One private answer is enough to distrust the name.
        if not all(map(is_public_address, addresses)):
            raise FetchError(FailureReason.UNSAFE_URL)
        # IPv4 first: some hosting networks have no IPv6 route.
        return sorted(addresses, key=lambda address: ":" in address)

    def send(
        self, method: str, url: str, *, body: bytes | None = None, headers: dict | None = None,
        max_bytes: int | None = None, interval: float | None = None,
    ) -> Response:
        """Send one request without following redirects. Retries a temporary failure once."""
        url = normalize_url(url)
        host = host_of(url)
        state = self._host(host)
        if not state.lock.acquire(timeout=self.limits.host_wait):
            raise FetchError(FailureReason.HOST_BUSY)
        try:
            for attempt in (1, 2):
                remaining = state.cooldown_until - self._clock()
                if remaining > 0:
                    raise FetchError(FailureReason.RATE_LIMITED, retry_after=remaining)
                addresses = self._public_addresses(host)
                gap = self.limits.host_interval if interval is None else interval
                wait = state.last_request + gap - self._clock()
                if attempt == 2:
                    wait = max(wait, self.limits.retry_delay)
                if wait > 0:
                    self._sleep(wait)
                try:
                    response = self._transport(
                        method, url, addresses[(attempt - 1) % len(addresses)],
                        {"User-Agent": USER_AGENT, **(headers or {})}, body,
                        max_bytes or self.limits.max_page_bytes, self.limits,
                    )
                except FetchError as error:
                    if attempt == 1 and error.reason in {FailureReason.TIMEOUT, FailureReason.CONNECTION_FAILED}:
                        continue
                    raise
                finally:
                    state.last_request = self._clock()
                status = response.status
                if status == 200 or status in REDIRECTS:
                    return response
                retry_after = retry_after_seconds(response.headers.get("retry-after"))
                if status == 429 or (status == 503 and retry_after):
                    pause = min(retry_after or self.limits.default_cooldown, self.limits.max_cooldown)
                    state.cooldown_until = self._clock() + pause
                    reason = FailureReason.RATE_LIMITED if status == 429 else FailureReason.SERVER_ERROR
                    raise FetchError(reason, status, pause)
                if status >= 500:
                    if attempt == 1:
                        continue
                    raise FetchError(FailureReason.SERVER_ERROR, status)
                raise FetchError({
                    401: FailureReason.ACCESS_DENIED, 402: FailureReason.PAYWALLED,
                    403: FailureReason.ACCESS_DENIED, 404: FailureReason.NOT_FOUND,
                    410: FailureReason.NOT_FOUND, 451: FailureReason.ACCESS_DENIED,
                }.get(status, FailureReason.HTTP_ERROR), status)
            raise AssertionError("unreachable")
        finally:
            state.lock.release()

    def get(
        self, url: str, *, accept: tuple[str, ...] = HTML_TYPES, max_bytes: int | None = None, robots: bool = True
    ) -> Response:
        """Fetch a page, re-checking the address and robots.txt at every redirect."""
        url = normalize_url(url)
        for _ in range(self.limits.max_redirects + 1):
            if robots and not self.robots_allow(url):
                raise FetchError(FailureReason.ROBOTS_DISALLOWED)
            response = self.send("GET", url, headers={"Accept": ", ".join(accept)}, max_bytes=max_bytes)
            if response.status == 200:
                if response.content_type not in accept:
                    raise FetchError(FailureReason.NOT_HTML, 200)
                return response
            url = redirect_target(response)
        raise FetchError(FailureReason.TOO_MANY_REDIRECTS)

    def robots_allow(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        with self._guard:
            cached = self._robots.get(origin)
        if cached and cached[0] > self._clock():
            rules = cached[1]
        else:
            try:
                page = self.get(
                    origin + "/robots.txt", accept=("text/plain", "text/html", "application/octet-stream", ""),
                    max_bytes=self.limits.max_robots_bytes, robots=False,
                )
                rules = parse_robots(page.body.decode("utf-8", "replace")) if page.content_type != "text/html" else []
            except FetchError as error:
                # A missing file allows everything. If the site refuses or cannot answer, do not assume consent.
                if error.status is None or error.status >= 500 or error.status == 429:
                    raise
                refused = error.reason is FailureReason.ACCESS_DENIED
                rules = [] if 400 <= error.status < 500 and not refused else None
            with self._guard:
                self._robots[origin] = (self._clock() + self.limits.robots_ttl, rules)
                while len(self._robots) > MAX_HOSTS:
                    self._robots.popitem(last=False)
        if rules is None:
            return False
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        matches = [(len(path), allowed) for allowed, path in rules if _robots_match(path, target)]
        # The longest rule wins, and Allow wins a tie.
        return max(matches)[1] if matches else True


def redirect_target(response: Response) -> str:
    location = response.headers.get("location", "")
    if not location:
        raise FetchError(FailureReason.HTTP_ERROR, response.status)
    try:
        # Header bytes arrive as Latin-1, but sites with Tamil paths send UTF-8.
        location = location.encode("latin-1").decode("utf-8")
    except UnicodeError:
        pass
    return normalize_url(urljoin(response.url, location.strip().replace(" ", "%20")))


def parse_robots(text: str) -> list[tuple[bool, str]]:
    """Return (allowed, path) rules that apply to this client."""
    groups: dict[str, list[tuple[bool, str]]] = {}
    agents: list[str] = []
    reading_rules = False
    for line in text.lstrip("\ufeff").splitlines():
        key, _, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if reading_rules:
                agents, reading_rules = [], False
            agents.append(value.lower())
            groups.setdefault(value.lower(), [])
        elif key in {"allow", "disallow"}:
            reading_rules = True
            if value:
                for agent in agents:
                    groups[agent].append((key == "allow", requote_uri(value)))
    return groups.get(ROBOTS_NAME, groups.get("*", []))


def _robots_match(rule: str, target: str) -> bool:
    anchored = rule.endswith("$")
    pieces = (rule[:-1] if anchored else rule).split("*")
    if not target.startswith(pieces[0]):
        return False
    position = len(pieces[0])
    if anchored and len(pieces) == 1:
        return position == len(target)
    for index, piece in enumerate(pieces[1:], start=1):
        if anchored and index == len(pieces) - 1:
            return len(target) - len(piece) >= position and target.endswith(piece)
        found = target.find(piece, position)
        if found < 0:
            return False
        position = found + len(piece)
    return True
