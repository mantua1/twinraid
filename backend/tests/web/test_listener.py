"""Grenzen für Verbindungen: Überlastung, langsame Anfragen, Log-Flut (Konzept 5.1)."""

import asyncio
import logging
import socket
import threading
import time
from collections.abc import Iterator
from ipaddress import IPv4Network, IPv6Network

import pytest
import uvicorn
from starlette.responses import PlainTextResponse
from starlette.types import Receive, Scope, Send

from twinraid.web.listener import (
    ConnectionLimiter,
    LimitedSocket,
    RepeatedMessageFilter,
    RequestDeadlineProtocol,
    listen,
)

NETWORKS = (IPv4Network("192.0.2.0/24"), IPv6Network("2001:db8::/32"))
REQUEST = b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"


def limiter(per_client: int = 10, outside: int = 10, total: int = 100) -> ConnectionLimiter:
    return ConnectionLimiter(NETWORKS, per_client=per_client, outside=outside, total=total)


def test_one_client_cannot_take_the_places_of_others() -> None:
    limit = limiter(per_client=2)
    assert limit.acquire("192.0.2.1") == "192.0.2.1"
    assert limit.acquire("192.0.2.1") is not None
    assert limit.acquire("192.0.2.1") is None
    assert limit.acquire("::ffff:192.0.2.1") is None
    assert limit.acquire("192.0.2.2") is not None


def test_addresses_outside_share_one_small_quota() -> None:
    limit = limiter(outside=2)
    assert limit.acquire("198.51.100.1") is not None
    assert limit.acquire("203.0.113.1") is not None
    assert limit.acquire("203.0.113.2") is None
    assert limit.acquire("192.0.2.1") is not None


def test_ipv6_clients_count_per_prefix() -> None:
    limit = limiter(per_client=1)
    assert limit.acquire("2001:db8::1") is not None
    assert limit.acquire("2001:db8::2") is None


def test_healthcheck_connects_even_when_everything_is_full() -> None:
    limit = limiter(total=1)
    assert limit.acquire("192.0.2.1") is not None
    assert limit.acquire("192.0.2.2") is None
    assert limit.acquire("127.0.0.1") is not None


def test_released_places_are_free_again() -> None:
    limit = limiter(per_client=1)
    group = limit.acquire("192.0.2.1")
    assert group is not None
    limit.release(group)
    assert limit.open_connections == 0
    assert limit.acquire("192.0.2.1") is not None


def test_refusals_are_logged_once_per_minute(caplog: pytest.LogCaptureFixture) -> None:
    now = 0.0
    limit = ConnectionLimiter(NETWORKS, outside=0, clock=lambda: now)
    for _ in range(100):
        limit.acquire("198.51.100.1")
    assert len(caplog.records) == 1
    now = 61.0
    limit.acquire("198.51.100.1")
    assert len(caplog.records) == 2


def test_repeated_messages_are_dropped() -> None:
    now = 0.0
    repeated = RepeatedMessageFilter(clock=lambda: now)

    def passes(message: str, level: int = logging.WARNING) -> bool:
        return repeated.filter(logging.LogRecord("x", level, "", 0, message, None, None))

    assert passes("Invalid HTTP request received.")
    assert not passes("Invalid HTTP request received.")
    assert passes("socket.accept() out of system resource\nsocket: 1")
    assert not passes("socket.accept() out of system resource\nsocket: 2")
    assert passes("started", logging.INFO)
    assert passes("started", logging.INFO)
    now = 61.0
    assert passes("Invalid HTTP request received.")


class _FastDeadline(RequestDeadlineProtocol):
    request_deadline = 0.5


async def _app(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["path"] == "/slow":
        # Wie der Live-Datenstrom: Die Antwort dauert länger als die Frist.
        await asyncio.sleep(1.2)
    if scope["method"] == "POST":
        while (await receive()).get("more_body"):
            pass
    await PlainTextResponse("ok")(scope, receive, send)


@pytest.fixture
def server() -> Iterator[LimitedSocket]:
    """Echter uvicorn auf Loopback; alle Clients liegen im Kontingent „loopback“ (3 Plätze)."""
    sock = listen("127.0.0.1", 0, limiter(per_client=3))
    config = uvicorn.Config(
        _app, http=_FastDeadline, ws="none", lifespan="off", log_config=None, access_log=False
    )
    running = uvicorn.Server(config)
    thread = threading.Thread(target=running.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    while not running.started:
        time.sleep(0.01)
    yield sock
    running.should_exit = True
    thread.join(timeout=10)


def _connect(server: LimitedSocket, data: bytes = b"") -> socket.socket:
    client = socket.create_connection(server.getsockname(), timeout=5)
    if data:
        client.sendall(data)
    return client


def _read(client: socket.socket) -> bytes:
    received = b""
    try:
        while chunk := client.recv(4096):
            received += chunk
    except ConnectionResetError:
        pass
    client.close()
    return received


def test_half_open_connections_do_not_block_the_server(server: LimitedSocket) -> None:
    waiting = [_connect(server, b"GET / HTTP/1.1\r\nX-A: ") for _ in range(3)]
    time.sleep(0.1)
    assert _read(_connect(server)) == b""  # überzählig: sofort geschlossen
    assert [_read(client) for client in waiting] == [b"", b"", b""]  # Frist abgelaufen
    assert b"200 OK" in _read(_connect(server, REQUEST))
    time.sleep(0.1)
    assert server.limiter.open_connections == 0


@pytest.mark.parametrize(
    "start",
    [b"", b"GET / HTTP/1.1\r\n", b"POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 50\r\n\r\n{"],
    ids=["silent", "headers", "body"],
)
def test_single_bytes_do_not_extend_the_deadline(server: LimitedSocket, start: bytes) -> None:
    client = _connect(server, start)
    started = time.monotonic()
    try:
        while time.monotonic() - started < 4:
            client.sendall(b"a")
            time.sleep(0.1)
    except OSError:
        pass
    client.close()
    assert time.monotonic() - started < 3


def test_long_answers_are_not_cut_off(server: LimitedSocket) -> None:
    answer = _read(_connect(server, REQUEST.replace(b"GET /", b"GET /slow")))
    assert b"200 OK" in answer
    assert answer.endswith(b"ok")


def test_second_request_gets_its_own_deadline(server: LimitedSocket) -> None:
    client = _connect(server, b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
    assert b"200 OK" in client.recv(4096)
    client.sendall(b"GET / HTTP/1.1\r\n")
    started = time.monotonic()
    _read(client)
    assert time.monotonic() - started < 3
