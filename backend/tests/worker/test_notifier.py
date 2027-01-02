"""Benachrichtigungen über den Wächter (Konzept 3.6 und 4.8, ab v0.6.1)."""

import copy
import logging
from pathlib import Path

import pytest

from tests.support.guard_status import NOW, STATUS, guard_paths, protocol_4, raw
from twinraid.integrations.guard_orders import GuardOrderError, NotifyReason
from twinraid.integrations.source_guard import GuardReport, evaluate, read_observation
from twinraid.shared.actions import ActionBlocker, ActionOutcome
from twinraid.shared.source_guard import (
    GuardNotifyEvent,
    GuardOrderResult,
    GuardState,
    SourceGuardStatus,
)
from twinraid.worker.notifier import GAP_SECONDS, MAX_PENDING, Notifier

pytestmark = pytest.mark.anyio


def _report(directory: Path, *, switch: str | None = "on") -> GuardReport:
    """switch None: Wächter Version 5 (Protokoll 4)."""
    data = protocol_4() if switch is None else copy.deepcopy(STATUS)
    if switch is not None:
        data["notify"] = switch
    paths = guard_paths(directory)
    paths.status_file.write_bytes(raw(data))
    return evaluate(read_observation(paths), NOW)


class Bench:
    def __init__(self, report: GuardReport, *, notify_success: bool = False) -> None:
        self.report = report
        self.running = False
        self.time = 1000.0
        self.failure: ActionOutcome | None = None
        self.result = GuardOrderResult.NOTIFIED
        self.sent: list[tuple[GuardNotifyEvent, NotifyReason | None]] = []
        self.notifier = Notifier(
            self, self, notify_success=notify_success, monotonic=lambda: self.time
        )

    def is_running(self) -> bool:
        return self.running

    async def observe(self) -> GuardReport:
        return self.report

    async def notify(
        self, event: GuardNotifyEvent, reason: NotifyReason | None
    ) -> GuardOrderResult:
        self.sent.append((event, reason))
        if self.failure is not None:
            raise GuardOrderError(self.failure)
        return self.result


async def test_each_event_has_its_reason(tmp_path: Path) -> None:
    bench = Bench(_report(tmp_path))
    bench.notifier.scheduled_run_finished(ActionOutcome.WOL_FAILED)
    bench.notifier.term_skipped(ActionBlocker.TARGET_OFFLINE)
    bench.notifier.term_missed()
    bench.notifier.automatic_shutdown_failed(ActionOutcome.VM_RUNNING)
    for _ in range(4):
        await bench.notifier.tick()
        bench.time += GAP_SECONDS
    assert bench.sent == [
        (GuardNotifyEvent.SCHEDULE_FAILED, ActionOutcome.WOL_FAILED),
        (GuardNotifyEvent.SCHEDULE_SKIPPED, ActionBlocker.TARGET_OFFLINE),
        (GuardNotifyEvent.SCHEDULE_MISSED, None),
        (GuardNotifyEvent.AUTO_SHUTDOWN_FAILED, ActionOutcome.VM_RUNNING),
    ]


@pytest.mark.parametrize("wanted", [True, False])
async def test_success_only_on_request(tmp_path: Path, wanted: bool) -> None:
    bench = Bench(_report(tmp_path), notify_success=wanted)
    bench.notifier.scheduled_run_finished(ActionOutcome.SUCCESS)
    await bench.notifier.tick()
    assert bench.sent == ([(GuardNotifyEvent.SCHEDULE_OK, None)] if wanted else [])


async def test_never_during_a_run_and_one_per_minute(tmp_path: Path) -> None:
    bench = Bench(_report(tmp_path))
    bench.notifier.term_missed()
    bench.notifier.term_missed()
    bench.running = True
    await bench.notifier.tick()
    assert bench.sent == []
    bench.running = False
    await bench.notifier.tick()
    bench.time += GAP_SECONDS - 1
    await bench.notifier.tick()
    assert len(bench.sent) == 1
    bench.time += 1
    await bench.notifier.tick()
    assert len(bench.sent) == 2


@pytest.mark.parametrize(("switch", "expected"), [("off", "notify_off"), (None, "guard_version")])
async def test_not_sent_without_the_switch_or_with_version_5(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, switch: str | None, expected: str
) -> None:
    caplog.set_level(logging.INFO)
    bench = Bench(_report(tmp_path, switch=switch))
    bench.notifier.term_missed()
    await bench.notifier.tick()
    assert bench.sent == []
    assert f"notification schedule_missed - not sent: {expected}" in caplog.text


async def test_not_sent_to_an_inactive_guard(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    bench = Bench(GuardReport(SourceGuardStatus(state=GuardState.INACTIVE)))
    bench.notifier.term_missed()
    await bench.notifier.tick()
    assert bench.sent == []
    assert "not sent: source_guard_inactive" in caplog.text


async def test_failures_are_logged_and_not_repeated(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    bench = Bench(_report(tmp_path))
    bench.failure = ActionOutcome.SOURCE_GUARD_LOST
    bench.notifier.term_missed()
    await bench.notifier.tick()
    bench.failure = None
    bench.result = GuardOrderResult.NOTIFY_LIMITED
    bench.notifier.term_missed()
    bench.time += GAP_SECONDS
    await bench.notifier.tick()
    bench.time += GAP_SECONDS
    await bench.notifier.tick()
    assert len(bench.sent) == 2
    assert "failed: source_guard_lost" in caplog.text
    assert "notification schedule_missed -: notify_limited" in caplog.text


async def test_the_queue_is_bounded(tmp_path: Path) -> None:
    bench = Bench(_report(tmp_path))
    bench.notifier.term_missed()
    for _ in range(MAX_PENDING):
        bench.notifier.term_skipped(ActionBlocker.BUSY)
    await bench.notifier.tick()
    assert bench.sent == [(GuardNotifyEvent.SCHEDULE_SKIPPED, ActionBlocker.BUSY)]
