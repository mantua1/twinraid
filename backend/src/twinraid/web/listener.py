"""Annahme von Verbindungen: Grenzen gegen Überlastung (Konzept 5.1).

Der Netzfilter und alle weiteren Prüfungen arbeiten auf HTTP-Ebene, also erst nach
dem TLS-Handshake und den vollständigen Kopfzeilen. Ohne eigene Grenzen könnte jedes
Gerät, das den Port erreicht, mit vielen halb offenen Verbindungen alle
Dateideskriptoren des Web-Prozesses belegen und das Dashboard lahmlegen.

1. LimitedSocket zählt offene Verbindungen je Adresse und insgesamt. Was darüber
   liegt, wird sofort geschlossen, noch vor dem TLS-Handshake. Alle Adressen
   außerhalb von web.allowed_networks teilen sich ein kleines Kontingent; sie
   bekommen weiterhin 403.
2. RequestDeadlineProtocol schließt Verbindungen, deren Anfrage nicht rechtzeitig
   vollständig ankommt. Der Live-Datenstrom ist nicht betroffen, weil seine Anfrage
   längst vollständig ist.
3. RepeatedMessageFilter verhindert, dass Fremde das Container-Log füllen.
"""

import asyncio
import logging
import socket
import time
from collections import Counter
from collections.abc import Callable, Iterable
from ipaddress import IPv4Network, IPv6Network
from typing import Any

import h11
from uvicorn.protocols.http.h11_impl import H11Protocol

from twinraid.web.ratelimit import ip_key, normalize_ip

logger = logging.getLogger(__name__)

# Ein Browser hält höchstens sechs Verbindungen je Adresse offen.
MAX_CONNECTIONS_PER_CLIENT = 32
MAX_CONNECTIONS_OUTSIDE = 16
MAX_CONNECTIONS = 256
REQUEST_DEADLINE_SECONDS = 15.0
LOG_INTERVAL_SECONDS = 60.0

_OUTSIDE = "outside"
_LOOPBACK = "loopback"


class ConnectionLimiter:
    def __init__(
        self,
        networks: Iterable[IPv4Network | IPv6Network],
        per_client: int = MAX_CONNECTIONS_PER_CLIENT,
        outside: int = MAX_CONNECTIONS_OUTSIDE,
        total: int = MAX_CONNECTIONS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._networks = tuple(networks)
        self._per_client = per_client
        self._outside = outside
        self._total = total
        self._clock = clock
        self._open: Counter[str] = Counter()
        self._last_logged = float("-inf")

    @property
    def open_connections(self) -> int:
        return self._open.total()

    def group(self, address: str) -> str:
        """Kontingent einer Adresse. Loopback (Healthcheck) hat immer ein eigenes."""
        try:
            ip = normalize_ip(address)
        except ValueError:
            return _OUTSIDE
        if ip.is_loopback:
            return _LOOPBACK
        if any(ip in network for network in self._networks):
            return ip_key(address)
        return _OUTSIDE

    def acquire(self, address: str) -> str | None:
        """Belegt einen Platz und gibt sein Kontingent zurück; None, wenn keiner frei ist."""
        group = self.group(address)
        limit = self._outside if group == _OUTSIDE else self._per_client
        # Der Healthcheck darf nie an der Gesamtzahl scheitern: Sonst gälte der
        # Container bei einer Überlastung als defekt.
        full = group != _LOOPBACK and self.open_connections >= self._total
        if full or self._open[group] >= limit:
            self._log(address)
            return None
        self._open[group] += 1
        return group

    def release(self, group: str) -> None:
        self._open[group] -= 1
        if self._open[group] <= 0:
            del self._open[group]

    def _log(self, address: str) -> None:
        now = self._clock()
        if now - self._last_logged < LOG_INTERVAL_SECONDS:
            return
        self._last_logged = now
        logger.warning("Too many open connections; closing new ones from %s", address)


class _CountedSocket(socket.socket):
    """Angenommene Verbindung; gibt ihren Platz beim Schließen genau einmal zurück."""

    on_close: Callable[[], None] | None = None

    def close(self) -> None:
        on_close, self.on_close = self.on_close, None
        super().close()
        if on_close is not None:
            on_close()


class LimitedSocket(socket.socket):
    """Lauschender Socket, der überzählige Verbindungen sofort schließt."""

    limiter: ConnectionLimiter

    def accept(self) -> tuple[socket.socket, Any]:
        connection, address = super().accept()
        group = self.limiter.acquire(str(address[0]))
        if group is None:
            connection.close()
            # asyncio wartet danach auf die nächste Verbindung.
            raise ConnectionAbortedError("connection limit reached")
        counted = _CountedSocket(
            connection.family, connection.type, connection.proto, fileno=connection.detach()
        )
        counted.on_close = lambda: self.limiter.release(group)
        return counted, address


def listen(host: str, port: int, limiter: ConnectionLimiter) -> LimitedSocket:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = LimitedSocket(family, socket.SOCK_STREAM)
    try:
        sock.limiter = limiter
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


class RequestDeadlineProtocol(H11Protocol):
    """HTTP-Verbindung, deren Anfragen in REQUEST_DEADLINE_SECONDS vollständig sein müssen."""

    request_deadline = REQUEST_DEADLINE_SECONDS
    _deadline: asyncio.TimerHandle | None = None

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        self._arm()

    def data_received(self, data: bytes) -> None:
        super().data_received(data)
        if self.conn.their_state in (h11.IDLE, h11.SEND_BODY):
            # Die Frist läuft ab dem Beginn der Anfrage; weitere Bytes verlängern sie nicht.
            self._arm()
        else:
            self._disarm()

    def connection_lost(self, exc: Exception | None) -> None:
        self._disarm()
        super().connection_lost(exc)

    def _arm(self) -> None:
        if self._deadline is None:
            self._deadline = self.loop.call_later(self.request_deadline, self._expire)

    def _disarm(self) -> None:
        if self._deadline is not None:
            self._deadline.cancel()
            self._deadline = None

    def _expire(self) -> None:
        self._deadline = None
        # abort statt close: Ein Client, der nichts abnimmt, hielte die Verbindung sonst offen.
        self.transport.abort()


class RepeatedMessageFilter(logging.Filter):
    """Lässt dieselbe Meldung höchstens einmal pro Minute durch."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__()
        self._clock = clock
        self._last: dict[str, float] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno < logging.WARNING:
            return True
        # Der Text ohne Parameter; bei asyncio beginnt er mit der festen Beschreibung.
        key = str(record.msg).split("\n", 1)[0]
        now = self._clock()
        if now - self._last.get(key, float("-inf")) < LOG_INTERVAL_SECONDS:
            return False
        if len(self._last) > 100:
            self._last.clear()
        self._last[key] = now
        return True


def limit_repeated_messages() -> None:
    """uvicorn meldet jede ungültige Anfrage, asyncio jeden Fehler beim Annehmen."""
    for name in ("uvicorn.error", "asyncio"):
        logging.getLogger(name).addFilter(RepeatedMessageFilter())
