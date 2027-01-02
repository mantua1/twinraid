"""Benachrichtigungen über den Wächter auf Klein (Konzept 3.6 und 4.8, E31, ab v0.6.1).

Der Worker meldet das Ergebnis geplanter Läufe, ausgelassene und verpasste Termine und ein
gescheitertes automatisches Herunterfahren mit dem Auftrag notify. Betreff und Text stehen fest
im Wächter; von hier kommen nur Ereignis und Grund aus festen Listen.

Gesendet wird nie mitten in einem Lauf und höchstens eine Meldung pro Minute, wie es der Wächter
verlangt. Ist er nicht aktiv, meldet Protokoll 4 oder steht der Schalter auf off, entfällt die
Meldung: Kachel, Aktionslog und Historie zeigen das Ergebnis weiterhin. Die Warteschlange steht
nur im Speicher.
"""

import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from twinraid.integrations.guard_orders import GuardOrderError, NotifyReason
from twinraid.integrations.source_guard import GuardReport
from twinraid.shared.actions import ActionBlocker, ActionOutcome
from twinraid.shared.source_guard import GuardNotifyEvent, GuardOrderResult, GuardState

logger = logging.getLogger(__name__)

TICK_SECONDS = 5.0
# Der Wächter nimmt höchstens eine Meldung je 60 s an; 2 s Reserve.
GAP_SECONDS = 62.0
# Mehr wartet nie; ältere Meldungen verfallen zuerst.
MAX_PENDING = 10


class NotifyChannel(Protocol):
    async def observe(self) -> GuardReport: ...

    async def notify(
        self, event: GuardNotifyEvent, reason: NotifyReason | None
    ) -> GuardOrderResult: ...


class SyncState(Protocol):
    def is_running(self) -> bool: ...


@dataclass(frozen=True)
class _Message:
    event: GuardNotifyEvent
    reason: NotifyReason | None

    def __str__(self) -> str:
        return f"{self.event.value} {self.reason.value if self.reason is not None else '-'}"


class Notifier:
    def __init__(
        self,
        channel: NotifyChannel,
        sync: SyncState,
        *,
        notify_success: bool,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._channel = channel
        self._sync = sync
        self._notify_success = notify_success
        self._monotonic = monotonic
        self._sleep = sleep
        self._pending: deque[_Message] = deque(maxlen=MAX_PENDING)
        self._last_sent: float | None = None

    # --- Ereignisse (Konzept 3.6, „Wer meldet“) ---

    def scheduled_run_finished(self, outcome: ActionOutcome) -> None:
        if outcome is not ActionOutcome.SUCCESS:
            self._add(GuardNotifyEvent.SCHEDULE_FAILED, outcome)
        elif self._notify_success:
            self._add(GuardNotifyEvent.SCHEDULE_OK, None)

    def term_skipped(self, reason: ActionBlocker) -> None:
        self._add(GuardNotifyEvent.SCHEDULE_SKIPPED, reason)

    def term_missed(self) -> None:
        self._add(GuardNotifyEvent.SCHEDULE_MISSED, None)

    def automatic_shutdown_failed(self, outcome: ActionOutcome) -> None:
        self._add(GuardNotifyEvent.AUTO_SHUTDOWN_FAILED, outcome)

    def _add(self, event: GuardNotifyEvent, reason: NotifyReason | None) -> None:
        self._pending.append(_Message(event, reason))

    # --- Senden ---

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # Eine Meldung darf den Worker nie beenden.
                logger.exception("notification failed unexpectedly")
            await self._sleep(TICK_SECONDS)

    async def tick(self) -> None:
        if not self._pending or self._sync.is_running():
            return
        if self._last_sent is not None and self._monotonic() < self._last_sent + GAP_SECONDS:
            return
        message = self._pending.popleft()
        skipped = self._unavailable(await self._channel.observe())
        if skipped is not None:
            logger.info("notification %s not sent: %s", message, skipped)
            return
        self._last_sent = self._monotonic()
        try:
            result = await self._channel.notify(message.event, message.reason)
        except GuardOrderError as failure:
            logger.warning("notification %s failed: %s", message, failure.outcome.value)
            return
        level = logging.INFO if result is GuardOrderResult.NOTIFIED else logging.WARNING
        logger.log(level, "notification %s: %s", message, result.value)

    @staticmethod
    def _unavailable(report: GuardReport) -> str | None:
        """Fester Grund, warum nicht gesendet wird; None: senden."""
        details = report.status.details
        if report.status.state is not GuardState.ACTIVE or details is None:
            return "source_guard_inactive"
        if details.notify is None:
            return "guard_version"
        if not details.notify:
            return "notify_off"
        return None
