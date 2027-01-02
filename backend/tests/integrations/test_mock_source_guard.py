"""Simulierter Wächter (Konzept 6.4): Standard, Fehler und Rundlauf."""

import asyncio
import os
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from twinraid.integrations.guard_orders import GuardOrderError
from twinraid.integrations.mocks.guard_jobs import GIB, MIB
from twinraid.integrations.mocks.lab import fault_flag, set_flag, tour_flag
from twinraid.integrations.mocks.source_guard import (
    GUARD_SCENARIO,
    MOCK_CONTAINER,
    MOCK_DATASET,
    MockSourceGuard,
)
from twinraid.integrations.mocks.status import STEP_SECONDS
from twinraid.shared.actions import ActionOutcome
from twinraid.shared.source_guard import (
    GuardBlocker,
    GuardCheckResult,
    GuardConfirmReason,
    GuardContainerState,
    GuardDatasetProblem,
    GuardDatasetResult,
    GuardDetails,
    GuardError,
    GuardJob,
    GuardJobReason,
    GuardJobResult,
    GuardJobState,
    GuardOrder,
    GuardOrderResult,
    GuardRestart,
    GuardRunEnd,
    GuardSelfDataset,
    GuardSetupProblem,
    GuardState,
    GuardStatusProblem,
    GuardZfsState,
)
from twinraid.shared.status import StatusNotice

NOW = datetime(2026, 10, 19, 12, 0, 2, tzinfo=UTC)


def _guard(tmp_path: Path, now: list[datetime], ticks: list[float]) -> MockSourceGuard:
    return MockSourceGuard(tmp_path, monotonic=lambda: ticks[0], clock=lambda: now[0])


def _switch(tmp_path: Path, name: str, at: datetime) -> None:
    flag = fault_flag(tmp_path, name)
    set_flag(flag, True)
    os.utime(flag, (at.timestamp(), at.timestamp()))


def test_default_is_active(tmp_path: Path) -> None:
    guard = _guard(tmp_path, [NOW], [0.0])
    report = guard.report()
    status = report.status
    assert status.state is GuardState.ACTIVE
    # Der Wächter schreibt alle 5 Sekunden: 12:00:00, Alter 2 s.
    assert status.heartbeat_at == NOW - timedelta(seconds=2)
    assert status.heartbeat_age_seconds == 2
    details = status.details
    assert details is not None
    assert [(item.name, item.state) for item in details.allowed] == [
        (MOCK_CONTAINER, GuardContainerState.RUNNING)
    ]
    assert [(item.name, item.compression) for item in details.zfs.datasets] == [
        (MOCK_DATASET, "on")
    ]
    assert details.run is None
    assert details.run_allowed_at is None
    # Ab v0.5.3: 5 min zwischen zwei Snapshots, also immer der Hinweis auf den Testwert.
    assert details.limits.min_snapshot_interval_minutes == 5
    assert report.notices == (StatusNotice.SOURCE_SNAPSHOT_INTERVAL_TEST,)
    # Snapshots auf Klein: 10 eigene, der älteste vor 6 Tagen, Basis gehalten, Lesezeichen.
    (dataset,) = details.zfs.datasets
    assert (dataset.snapshots, dataset.bookmark) == (10, True)
    assert dataset.oldest_snapshot_at == (NOW - timedelta(days=6)).replace(microsecond=0)
    assert dataset.base_created_at == NOW - timedelta(days=1)


def test_fault_inactive_since_switching_it_on(tmp_path: Path) -> None:
    since = NOW - timedelta(minutes=3)
    _switch(tmp_path, "source-guard-inactive", since)
    status = _guard(tmp_path, [NOW], [0.0]).report().status
    assert status.state is GuardState.INACTIVE
    assert status.heartbeat_at == since
    assert status.details is None


def test_fault_lost(tmp_path: Path) -> None:
    _switch(tmp_path, "source-guard-lost", NOW)
    status = _guard(tmp_path, [NOW], [0.0]).report().status
    assert status.state is GuardState.ERROR
    assert status.error is GuardError.STATE_LOST
    assert status.details is not None


def test_fault_start_failed_then_pause(tmp_path: Path) -> None:
    closed = NOW - timedelta(minutes=1)
    _switch(tmp_path, "source-guard-start-failed", closed)
    now = [NOW]
    guard = _guard(tmp_path, now, [0.0])
    details = guard.report().status.details
    assert details is not None
    assert details.last_run is not None
    assert details.last_run.closed_at == closed
    assert [item.result for item in details.last_run.containers] == [GuardRestart.START_FAILED]
    assert details.allowed[0].state is GuardContainerState.STOPPED
    assert details.run_allowed_at == closed + timedelta(minutes=30)
    # Nach der Pause gibt es keinen frühesten Zeitpunkt mehr.
    now[0] = closed + timedelta(minutes=31)
    details = guard.report().status.details
    assert details is not None
    assert details.run_allowed_at is None
    assert details.last_run is not None


def test_faults_combined(tmp_path: Path) -> None:
    _switch(tmp_path, "source-guard-lost", NOW)
    _switch(tmp_path, "source-guard-start-failed", NOW)
    status = _guard(tmp_path, [NOW], [0.0]).report().status
    assert status.error is GuardError.STATE_LOST
    assert status.details is not None
    assert status.details.last_run is not None
    _switch(tmp_path, "source-guard-inactive", NOW)
    assert _guard(tmp_path, [NOW], [0.0]).report().status.state is GuardState.INACTIVE


def test_tour_shows_every_state(tmp_path: Path) -> None:
    """Konzept 6.4: jeder Zustand, jeder Fehler und jeder Hinweis des Wächters."""
    set_flag(tour_flag(tmp_path), True)
    now = [NOW]
    ticks = [0.0]
    guard = _guard(tmp_path, now, ticks)
    states: set[GuardState] = set()
    setup: set[GuardSetupProblem] = set()
    problems: set[GuardStatusProblem] = set()
    errors: set[GuardError] = set()
    containers: set[GuardContainerState] = set()
    ends: set[GuardRunEnd] = set()
    restarts: set[GuardRestart] = set()
    self_datasets: set[GuardSelfDataset] = set()
    zfs_states: set[GuardZfsState] = set()
    notices: set[StatusNotice] = set()
    compressions: set[str | None] = set()
    seen_run = seen_pause = seen_never = False
    for step in range(len(GUARD_SCENARIO)):
        ticks[0] = step * STEP_SECONDS + 1
        now[0] = NOW + timedelta(seconds=step * STEP_SECONDS + 1)
        assert guard.tour_step() == step
        report = guard.report()
        status = report.status
        notices.update(report.notices)
        states.add(status.state)
        if status.setup_problem is not None:
            setup.add(status.setup_problem)
        if status.status_problem is not None:
            problems.add(status.status_problem)
        if status.error is not None:
            errors.add(status.error)
        if status.state is GuardState.INACTIVE and status.heartbeat_at is None:
            seen_never = True
        details = status.details
        if details is None:
            continue
        containers.update(item.state for item in details.allowed)
        self_datasets.add(details.zfs.self_dataset)
        zfs_states.add(details.zfs.state)
        compressions.update(item.compression for item in details.zfs.datasets)
        if details.run is not None:
            seen_run = True
        if details.run_allowed_at is not None:
            seen_pause = True
        if details.last_run is not None:
            ends.add(details.last_run.reason)
            restarts.update(item.result for item in details.last_run.containers)
    assert states == set(GuardState)
    assert setup == set(GuardSetupProblem)
    assert problems == set(GuardStatusProblem)
    assert errors == set(GuardError)
    assert containers == set(GuardContainerState)
    assert ends == set(GuardRunEnd)
    assert restarts == set(GuardRestart)
    assert self_datasets == set(GuardSelfDataset)
    assert zfs_states == set(GuardZfsState)
    assert notices == {
        StatusNotice.SOURCE_CONNECT_PLUGIN,
        StatusNotice.SOURCE_FLASH_BACKUP,
        StatusNotice.SOURCE_FLASH_SHARE,
        StatusNotice.SOURCE_BASE_HOLD_MISSING,
        StatusNotice.SOURCE_GUARD_ALLOWS_SELF,
        StatusNotice.SOURCE_SNAPSHOT_INTERVAL_TEST,
    }
    assert {"on", "lz4", "off", None} <= compressions
    assert seen_run
    assert seen_pause
    assert seen_never
    # Danach beginnt der Rundlauf von vorn.
    ticks[0] = len(GUARD_SCENARIO) * STEP_SECONDS
    assert guard.tour_step() == 0


def test_tour_ends_with_the_flag(tmp_path: Path) -> None:
    set_flag(tour_flag(tmp_path), True)
    ticks = [0.0]
    guard = _guard(tmp_path, [NOW], ticks)
    ticks[0] = STEP_SECONDS + 1
    assert guard.report().status.state is GuardState.NOT_MOUNTED
    set_flag(tour_flag(tmp_path), False)
    assert guard.report().status.state is GuardState.ACTIVE


# --- Aufträge und Job des Probelaufs (Konzept 6.4, ab v0.5.1) ---------------------------------

SHARES = ("appdata", "dokumente")


async def _no_sleep(_seconds: float) -> None:
    return None


def _job_guard(
    tmp_path: Path,
    now: list[datetime],
    ticks: list[float],
    sleep: Callable[[float], Awaitable[None]] = _no_sleep,
) -> MockSourceGuard:
    return MockSourceGuard(
        tmp_path,
        monotonic=lambda: ticks[0],
        clock=lambda: now[0],
        sleep=sleep,
        datasets=SHARES,
    )


def _fault(tmp_path: Path, name: str) -> None:
    set_flag(fault_flag(tmp_path, name), True)


def _details(guard: MockSourceGuard) -> GuardDetails:
    details = guard.report().status.details
    assert details is not None
    return details


async def _prepared(guard: MockSourceGuard, ticks: list[float]) -> GuardJob:
    assert await guard.order(GuardOrder.SNAPSHOT) is GuardOrderResult.CREATED
    assert await guard.order(GuardOrder.PREPARE) is GuardOrderResult.PREPARING
    ticks[0] += 6
    job = _details(guard).job
    assert job is not None
    return job


@pytest.mark.anyio
async def test_datasets_follow_the_shares(tmp_path: Path) -> None:
    details = _details(_job_guard(tmp_path, [NOW], [0.0]))
    assert [item.name for item in details.zfs.datasets] == list(SHARES)
    # Version 5 des Wächters (Protokoll 4, ab v0.5.5).
    assert (details.version, details.protocol) == (6, 5)
    assert (details.target_configured, details.target_key, details.target_known_host) == (
        True,
        True,
        True,
    )
    assert details.last_seq == 0
    assert details.job is None
    assert details.target_check is None


@pytest.mark.anyio
async def test_dry_run_orders(tmp_path: Path) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    assert await guard.order(GuardOrder.PREPARE) is GuardOrderResult.NO_JOB
    assert await guard.order(GuardOrder.SNAPSHOT) is GuardOrderResult.CREATED
    details = _details(guard)
    assert details.last_seq == 2
    assert details.last_order is not None
    assert (details.last_order.seq, details.last_order.order) == (2, GuardOrder.SNAPSHOT)
    job = details.job
    assert job is not None
    assert (job.id, job.state, job.snapshot) == (
        2,
        GuardJobState.SNAPSHOT,
        "twinraid-20261019T120002Z",
    )
    assert [item.name for item in job.datasets] == list(SHARES)
    assert await guard.order(GuardOrder.SNAPSHOT) is GuardOrderResult.JOB_OPEN
    assert await guard.order(GuardOrder.PREPARE) is GuardOrderResult.PREPARING
    assert await guard.order(GuardOrder.PREPARE) is GuardOrderResult.WRONG_STATE
    # prepare dauert 6 s.
    ticks[0] = 5.9
    job = _details(guard).job
    assert job is not None
    assert job.state is GuardJobState.PREPARING
    ticks[0] = 6.0
    details = _details(guard)
    job = details.job
    assert job is not None
    assert job.state is GuardJobState.PREPARED
    assert (job.send_ready, job.blockers, job.confirm_reasons) == (True, (), ())
    for item in job.datasets:
        assert (item.mode, item.base_type) == ("incremental", "snapshot")
        assert (item.deleted, item.modified, item.added, item.renamed) == (12, 34, 56, 2)
        assert (item.referenced, item.base_referenced, item.size) == (
            2 * GIB,
            21 * GIB // 10,
            350 * MIB,
        )
    check = details.target_check
    assert check is not None
    assert check.result is GuardCheckResult.OK
    assert check.summary is not None
    assert (check.summary.available, check.summary.size, check.summary.reserve_percent) == (
        1000 * GIB,
        2000 * GIB,
        15,
    )
    assert [(m.name, m.state, m.count) for m in check.mirrors] == [
        (name, "mirror", 20) for name in SHARES
    ]
    assert {m.oldest_created for m in check.mirrors} == {
        NOW.replace(microsecond=0) - timedelta(days=29)
    }
    assert await guard.order(GuardOrder.CLOSE) is GuardOrderResult.CLOSED
    job = _details(guard).job
    assert job is not None
    assert (job.state, job.result) == (GuardJobState.CLOSED, GuardJobResult.CLOSED)
    assert await guard.order(GuardOrder.CLOSE) is GuardOrderResult.NO_JOB
    # Ohne offenen Job: nichts freizugeben, nichts zu senden.
    for order in (GuardOrder.CONFIRM, GuardOrder.SEND):
        assert await guard.order(order) is GuardOrderResult.NO_JOB


@pytest.mark.anyio
async def test_job_without_answer_times_out(tmp_path: Path) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    await guard.order(GuardOrder.SNAPSHOT)
    now[0] = NOW + timedelta(minutes=30)
    job = _details(guard).job
    assert job is not None
    assert (job.state, job.result) == (GuardJobState.CLOSED, GuardJobResult.JOB_TIMEOUT)


@pytest.mark.parametrize(
    ("fault", "state", "reasons", "blockers"),
    [
        (
            "sync-deletions",
            GuardJobState.AWAITING_CONFIRM,
            (GuardConfirmReason.DELETIONS,),
            (),
        ),
        (
            "sync-empty-source",
            GuardJobState.AWAITING_CONFIRM,
            (GuardConfirmReason.SHRUNK,),
            (),
        ),
        ("sync-target-refused", GuardJobState.PREPARED, (), (GuardBlocker.SPACE_LOW,)),
        ("target-exists", GuardJobState.PREPARED, (), (GuardBlocker.TARGET_EXISTS,)),
        ("target-clone", GuardJobState.PREPARED, (), (GuardBlocker.CLONE_ACTIVE,)),
    ],
)
@pytest.mark.anyio
async def test_dry_run_faults(
    tmp_path: Path,
    fault: str,
    state: GuardJobState,
    reasons: tuple[GuardConfirmReason, ...],
    blockers: tuple[GuardBlocker, ...],
) -> None:
    set_flag(fault_flag(tmp_path, fault), True)
    ticks = [0.0]
    guard = _job_guard(tmp_path, [NOW], ticks)
    job = await _prepared(guard, ticks)
    assert (job.state, job.confirm_reasons, job.blockers) == (state, reasons, blockers)
    assert job.send_ready is (not blockers)
    check = _details(guard).target_check
    assert check is not None
    assert check.summary is not None
    if fault == "sync-deletions":
        assert [item.deleted for item in job.datasets] == [1500, 1500]
    elif fault == "sync-empty-source":
        assert [item.referenced for item in job.datasets] == [300 * MIB, 300 * MIB]
    elif fault == "sync-target-refused":
        assert check.summary.available == 100 * GIB
    elif fault == "target-exists":
        assert [item.problem for item in job.datasets] == [GuardDatasetProblem.TARGET_EXISTS] * 2
        assert [mirror.state for mirror in check.mirrors] == ["foreign", "foreign"]
    else:
        assert check.summary.clones == 1


@pytest.mark.anyio
async def test_inactive_guard_takes_no_orders(tmp_path: Path) -> None:
    _switch(tmp_path, "source-guard-inactive", NOW)
    guard = _job_guard(tmp_path, [NOW], [0.0])
    with pytest.raises(GuardOrderError) as caught:
        await guard.order(GuardOrder.SNAPSHOT)
    assert caught.value.outcome is ActionOutcome.SOURCE_GUARD_INACTIVE
    _switch(tmp_path, "source-guard-lost", NOW)
    fault_flag(tmp_path, "source-guard-inactive").unlink()
    with pytest.raises(GuardOrderError) as caught:
        await guard.order(GuardOrder.SNAPSHOT)
    assert caught.value.outcome is ActionOutcome.SOURCE_GUARD_LOST


# --- Lauf, Freigabe und Senden (ab v0.5.2) ----------------------------------------------------


@pytest.mark.anyio
async def test_run_orders(tmp_path: Path) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    assert await guard.order(GuardOrder.PING) is GuardOrderResult.NO_RUN
    assert await guard.order(GuardOrder.STOP, MOCK_CONTAINER) is GuardOrderResult.NO_RUN
    assert await guard.order(GuardOrder.BEGIN) is GuardOrderResult.OPENED
    assert await guard.order(GuardOrder.BEGIN) is GuardOrderResult.RUN_OPEN
    assert await guard.order(GuardOrder.STOP, "fremd") is GuardOrderResult.NOT_ALLOWED
    assert await guard.order(GuardOrder.STOP, MOCK_CONTAINER) is GuardOrderResult.STOPPED
    assert await guard.order(GuardOrder.STOP, MOCK_CONTAINER) is GuardOrderResult.NOT_RUNNING
    details = _details(guard)
    assert details.run is not None
    assert details.run.stopped == (MOCK_CONTAINER,)
    assert details.allowed[0].state is GuardContainerState.STOPPED
    # prepare erst nach finish (Konzept 3.6).
    assert await guard.order(GuardOrder.SNAPSHOT) is GuardOrderResult.CREATED
    assert await guard.order(GuardOrder.PREPARE) is GuardOrderResult.RUN_OPEN
    now[0] += timedelta(seconds=100)
    assert await guard.order(GuardOrder.PING) is GuardOrderResult.EXTENDED
    assert await guard.order(GuardOrder.FINISH) is GuardOrderResult.FINISHED
    details = _details(guard)
    assert details.run is None
    assert details.allowed[0].state is GuardContainerState.RUNNING
    assert details.last_run is not None
    assert details.last_run.reason is GuardRunEnd.FINISH
    assert [c.result for c in details.last_run.containers] == [GuardRestart.STARTED]
    # Pause zwischen zwei Läufen, in der Simulation 2 min.
    assert details.run_allowed_at == (now[0] + timedelta(minutes=2)).replace(microsecond=0)
    assert await guard.order(GuardOrder.CLOSE) is GuardOrderResult.CLOSED
    assert await guard.order(GuardOrder.BEGIN) is GuardOrderResult.TOO_SOON
    now[0] += timedelta(minutes=2)
    assert _details(guard).run_allowed_at is None
    assert await guard.order(GuardOrder.BEGIN) is GuardOrderResult.OPENED


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("advance", "reason"),
    [
        (timedelta(seconds=121), GuardRunEnd.DEADMAN_HEARTBEAT),
        (timedelta(minutes=21), GuardRunEnd.DEADMAN_MAX),
    ],
)
async def test_deadman(tmp_path: Path, advance: timedelta, reason: GuardRunEnd) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    assert await guard.order(GuardOrder.BEGIN) is GuardOrderResult.OPENED
    assert await guard.order(GuardOrder.STOP, MOCK_CONTAINER) is GuardOrderResult.STOPPED
    if reason is GuardRunEnd.DEADMAN_MAX:
        # Lebenszeichen verlängern nur die Herzschlag-Frist, nie die Höchstzeit.
        for _ in range(10):
            now[0] += timedelta(seconds=110)
            assert await guard.order(GuardOrder.PING) is GuardOrderResult.EXTENDED
        now[0] = NOW + advance
    else:
        now[0] += advance
    details = _details(guard)
    assert details.run is None
    assert details.last_run is not None
    assert details.last_run.reason is reason
    assert details.allowed[0].state is GuardContainerState.RUNNING
    assert await guard.order(GuardOrder.PING) is GuardOrderResult.NO_RUN


@pytest.mark.anyio
async def test_start_failed_after_a_run(tmp_path: Path) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    assert await guard.order(GuardOrder.BEGIN) is GuardOrderResult.OPENED
    assert await guard.order(GuardOrder.STOP, MOCK_CONTAINER) is GuardOrderResult.STOPPED
    _switch(tmp_path, "source-guard-start-failed", NOW)
    assert await guard.order(GuardOrder.FINISH) is GuardOrderResult.FINISHED
    details = _details(guard)
    assert details.last_run is not None
    assert [c.result for c in details.last_run.containers] == [GuardRestart.START_FAILED]
    assert details.allowed[0].state is GuardContainerState.STOPPED


@pytest.mark.anyio
async def test_confirm_and_send(tmp_path: Path) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    set_flag(fault_flag(tmp_path, "sync-deletions"), True)
    job = await _prepared(guard, ticks)
    assert job.state is GuardJobState.AWAITING_CONFIRM
    assert await guard.order(GuardOrder.SEND) is GuardOrderResult.WRONG_STATE
    assert await guard.order(GuardOrder.CONFIRM) is GuardOrderResult.CONFIRMED
    assert await guard.order(GuardOrder.CONFIRM) is GuardOrderResult.NOT_NEEDED
    assert await guard.order(GuardOrder.SEND) is GuardOrderResult.SENDING
    # 25 MiB/s: nach 20 s ist die erste Share (350 MiB) fertig, die zweite zum Teil.
    ticks[0] += 20
    sending = _details(guard).job
    assert sending is not None
    assert sending.state is GuardJobState.SENDING
    first, second = sending.datasets
    assert (first.sent, first.result) == (350 * MIB, GuardDatasetResult.OK)
    assert (second.sent, second.result) == (150 * MIB, None)
    ticks[0] += 10
    done = _details(guard).job
    assert done is not None
    assert (done.state, done.result) == (GuardJobState.DONE, GuardJobResult.OK)
    bases = {dataset.base_created_at for dataset in _details(guard).zfs.datasets}
    assert bases == {done.created_at}


@pytest.mark.anyio
@pytest.mark.parametrize("fault", ["sync-send-error", "sync-slow"])
async def test_send_faults(tmp_path: Path, fault: str) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    set_flag(fault_flag(tmp_path, fault), True)
    await _prepared(guard, ticks)
    assert await guard.order(GuardOrder.SEND) is GuardOrderResult.SENDING
    ticks[0] += 30
    job = _details(guard).job
    assert job is not None
    if fault == "sync-slow":
        # 1 MiB/s: knapp 6 min je Share.
        assert job.state is GuardJobState.SENDING
        assert job.datasets[0].sent == 30 * MIB
        assert await guard.order(GuardOrder.CLOSE) is GuardOrderResult.CLOSED
        return
    assert (job.state, job.result, job.reason) == (
        GuardJobState.FAILED,
        GuardJobResult.SEND_FAILED,
        GuardJobReason.UNREACHABLE,
    )
    assert [item.result for item in job.datasets] == [
        GuardDatasetResult.OK,
        GuardDatasetResult.SEND_FAILED,
    ]
    # Nur die gesendete Share bekommt eine neue Basis; die andere behält die alte.
    bases = [dataset.base_created_at for dataset in _details(guard).zfs.datasets]
    assert bases == [job.created_at, NOW - timedelta(days=1)]


@pytest.mark.anyio
async def test_send_needs_a_ready_job(tmp_path: Path) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    set_flag(fault_flag(tmp_path, "sync-target-refused"), True)
    await _prepared(guard, ticks)
    assert await guard.order(GuardOrder.SEND) is GuardOrderResult.NOT_READY


@pytest.mark.anyio
async def test_post_writes_without_waiting(tmp_path: Path) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    await guard.order(GuardOrder.BEGIN)
    await guard.post(GuardOrder.FINISH)
    assert _details(guard).run is None


# --- Ab v0.5.3: Abstand zwischen Snapshots, Zahlen beider Seiten, sync-first-run -------------


@pytest.mark.anyio
async def test_snapshot_interval_of_five_minutes(tmp_path: Path) -> None:
    """Ab v0.5.5 zählt nur ein gesendeter Snapshot für den Abstand (Konzept 6.4)."""
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    job = await _prepared(guard, ticks)
    assert await guard.order(GuardOrder.SEND) is GuardOrderResult.SENDING
    now[0] = job.created_at + timedelta(seconds=40)
    ticks[0] += 40
    assert _details(guard).snapshot_allowed_at == job.created_at + timedelta(minutes=5)
    now[0] = job.created_at + timedelta(minutes=4, seconds=59)
    assert await guard.order(GuardOrder.SNAPSHOT) is GuardOrderResult.TOO_SOON
    now[0] = job.created_at + timedelta(minutes=5)
    assert await guard.order(GuardOrder.SNAPSHOT) is GuardOrderResult.CREATED
    assert _details(guard).snapshot_allowed_at is None


@pytest.mark.anyio
async def test_dry_run_snapshot_is_discarded(tmp_path: Path) -> None:
    """Ab v0.5.5: Probelauf verwirft seinen Snapshot; danach 10 s Pause, kein Abstand."""
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    before = _details(guard).zfs.datasets[0]
    job = await _prepared(guard, ticks)
    assert _details(guard).zfs.datasets[0].newest_snapshot_at == job.created_at
    assert await guard.order(GuardOrder.CLOSE) is GuardOrderResult.CLOSED
    details = _details(guard)
    after = details.zfs.datasets[0]
    assert (after.snapshots, after.newest_snapshot_at) == (
        before.snapshots,
        before.newest_snapshot_at,
    )
    assert details.snapshot_allowed_at is None
    assert details.probe_allowed_at == (now[0] + timedelta(seconds=10)).replace(microsecond=0)
    now[0] += timedelta(seconds=9)
    assert await guard.order(GuardOrder.SNAPSHOT) is GuardOrderResult.TOO_SOON_PROBE
    now[0] += timedelta(seconds=1)
    assert await guard.order(GuardOrder.SNAPSHOT) is GuardOrderResult.CREATED


@pytest.mark.anyio
async def test_discard_refused_keeps_the_snapshot(tmp_path: Path) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    _fault(tmp_path, "discard-refused")
    job = await _prepared(guard, ticks)
    assert await guard.order(GuardOrder.CLOSE) is GuardOrderResult.CLOSED
    details = _details(guard)
    assert {item.snapshots for item in details.zfs.datasets} == {11}
    assert details.snapshot_allowed_at == job.created_at + timedelta(minutes=5)


@pytest.mark.anyio
async def test_slow_stop_reports_stopping(tmp_path: Path) -> None:
    now, ticks = [NOW], [0.0]
    sleeps: list[float] = []
    release = asyncio.Event()

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        await release.wait()

    guard = _job_guard(tmp_path, now, ticks, sleep=sleep)
    _fault(tmp_path, "slow-stop")
    await guard.order(GuardOrder.BEGIN)
    task = asyncio.create_task(guard.order(GuardOrder.STOP, "twinraid-testcontainer"))
    for _ in range(100):
        if sleeps:
            break
        await asyncio.sleep(0)
    assert sleeps == [60.0]
    assert guard.report().status.stopping is True
    release.set()
    assert await task is GuardOrderResult.STOPPED
    assert guard.report().status.stopping is False


@pytest.mark.anyio
async def test_snapshots_on_both_sides_after_a_sync(tmp_path: Path) -> None:
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    job = await _prepared(guard, ticks)
    # Jeder Snapshot zählt auf Klein einen mehr; Groß ändert sich erst mit dem Senden.
    assert {item.snapshots for item in _details(guard).zfs.datasets} == {11}
    before = _details(guard).target_check
    assert before is not None
    assert {m.count for m in before.mirrors} == {20}
    assert await guard.order(GuardOrder.SEND) is GuardOrderResult.SENDING
    now[0] = NOW + timedelta(seconds=40)
    ticks[0] += 40
    details = _details(guard)
    assert details.job is not None
    assert details.job.state is GuardJobState.DONE
    # Wie Version 4 des Wächters: frisches check nach dem Senden, ein Snapshot mehr.
    check = details.target_check
    assert check is not None
    assert check.at == now[0]
    assert [(m.count, m.newest_created) for m in check.mirrors] == [(21, job.created_at)] * 2
    assert {item.base_created_at for item in details.zfs.datasets} == {job.created_at}


@pytest.mark.anyio
async def test_fault_first_run(tmp_path: Path) -> None:
    """sync-first-run: alle Spiegel absent, vollständiger Strom ohne Zählungen (Konzept 6.4)."""
    now, ticks = [NOW], [0.0]
    guard = _job_guard(tmp_path, now, ticks)
    set_flag(fault_flag(tmp_path, "sync-first-run"), True)
    job = await _prepared(guard, ticks)
    assert (job.state, job.send_ready, job.blockers) == (GuardJobState.PREPARED, True, ())
    for item in job.datasets:
        assert (item.mode, item.base_type, item.size) == ("full", None, 350 * MIB)
        assert (item.deleted, item.modified, item.added, item.renamed) == (None,) * 4
    check = _details(guard).target_check
    assert check is not None
    assert [(m.state, m.count) for m in check.mirrors] == [("absent", None)] * 2
    assert await guard.order(GuardOrder.SEND) is GuardOrderResult.SENDING
    ticks[0] += 40
    check = _details(guard).target_check
    assert check is not None
    assert [(m.state, m.count, m.oldest_created) for m in check.mirrors] == [
        ("mirror", 1, job.created_at)
    ] * 2


def test_tour_shows_the_interval_notice(tmp_path: Path) -> None:
    """Der Rundlauf zeigt den Hinweis genau einmal, mit einem Abstand von 5 min."""
    set_flag(tour_flag(tmp_path), True)
    ticks = [0.0]
    guard = _guard(tmp_path, [NOW], ticks)
    found = []
    for step in range(len(GUARD_SCENARIO)):
        ticks[0] = step * STEP_SECONDS
        report = guard.report()
        if StatusNotice.SOURCE_SNAPSHOT_INTERVAL_TEST in report.notices:
            details = report.status.details
            assert details is not None
            found.append(details.limits.min_snapshot_interval_minutes)
    assert found == [5]
