"""An HTTP transport with one time limit for the whole request.

The limits of httpx restart with every piece of data, so a server that sends one byte at a time
could hold a request forever. Here each wait may only use the time that is left.
"""

from __future__ import annotations

import time

import httpcore
import httpx


class _Clock:
    def __init__(self, seconds: float):
        self._end = time.monotonic() + seconds

    def left(self, limit: float | None, error: type[Exception]) -> float:
        rest = self._end - time.monotonic()
        if rest <= 0:
            raise error("The time limit of the whole request was reached")
        return rest if limit is None else min(limit, rest)


class _Stream(httpcore.NetworkStream):
    def __init__(self, stream: httpcore.NetworkStream, clock: _Clock):
        self._stream, self._clock = stream, clock

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._stream.read(max_bytes, self._clock.left(timeout, httpcore.ReadTimeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._stream.write(buffer, self._clock.left(timeout, httpcore.WriteTimeout))

    def close(self) -> None:
        self._stream.close()

    def start_tls(self, ssl_context, server_hostname=None, timeout=None) -> httpcore.NetworkStream:
        limit = self._clock.left(timeout, httpcore.ConnectTimeout)
        return _Stream(self._stream.start_tls(ssl_context, server_hostname, limit), self._clock)

    def get_extra_info(self, info: str):
        return self._stream.get_extra_info(info)


class _Backend(httpcore.SyncBackend):
    def __init__(self, clock: _Clock):
        super().__init__()
        self._clock = clock

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None) -> httpcore.NetworkStream:
        limit = self._clock.left(timeout, httpcore.ConnectTimeout)
        return _Stream(super().connect_tcp(host, port, limit, local_address, socket_options), self._clock)


def deadline_transport(seconds: float) -> httpx.HTTPTransport:
    """For a client that is used once. The time starts now."""
    transport = httpx.HTTPTransport()
    transport._pool.close()
    # httpx has no public way to pass a network backend. tests/test_timeouts.py fails if this stops working.
    transport._pool = httpcore.ConnectionPool(
        ssl_context=httpx.create_ssl_context(), max_connections=1, network_backend=_Backend(_Clock(seconds))
    )
    return transport
