"""Status des Wächters lesen und auswerten (Konzept 3.6, „Lesen in TwinRaid“)."""

import copy
import logging
import math
import os
import re
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import REPO_ROOT
from tests.support.guard_status import (
    GUID,
    HEARTBEAT,
    NOW,
    OTHER_ID,
    OWN_ID,
    STATUS,
    changed,
    guard_paths,
    mount_line,
    mountinfo,
    protocol_4,
    raw,
)
from twinraid.integrations.source_guard import (
    HOLD_NOTICE_SECONDS,
    MAX_STATUS_BYTES,
    GuardObservation,
    GuardPaths,
    GuardReport,
    HoldNoticeDelay,
    InvalidStatusError,
    RealSourceGuard,
    StopWindow,
    check_mounts,
    evaluate,
    hold_missing,
    own_container_id,
    parse_mountinfo,
    parse_status,
    read_observation,
)
from twinraid.shared.source_guard import (
    GuardBlocker,
    GuardCheckResult,
    GuardConfirmReason,
    GuardContainerState,
    GuardDatasetProblem,
    GuardDatasetResult,
    GuardError,
    GuardErrorDetail,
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
from twinraid.sync.coordinator import pause_allowed_at, probe_allowed_at, snapshot_allowed_at

pytestmark = pytest.mark.anyio

SCRIPT = REPO_ROOT / "host-scripts" / "source-guard.sh"


def test_parse_mountinfo_unescapes_and_takes_the_topmost_mount() -> None:
    text = "\n".join(
        [
            mount_line(30, "/a", "/srv/worker/source-guard/state", "rw"),
            mount_line(31, "/b\\040c", "/srv/worker/source-guard/state", "ro,nosuid"),
            "garbage line",
        ]
    )
    mounts = parse_mountinfo(text)
    state = mounts["/srv/worker/source-guard/state"]
    assert state.root == "/b c"
    assert state.read_only is True


def test_own_container_id() -> None:
    text = mountinfo(Path("/srv/worker/source-guard"))
    assert own_container_id(text) == OWN_ID
    # Ohne Docker-Einbindungen oder mit zwei verschiedenen IDs: unbekannt.
    assert own_container_id(mount_line(20, "/", "/")) is None
    mixed = text + mount_line(24, f"/containers/{OTHER_ID}/hostname", "/etc/hostname") + "\n"
    assert own_container_id(mixed) is None
    # Ein Pfad, der nur so ähnlich aussieht, zählt nicht.
    assert own_container_id(mount_line(21, f"/x/{OWN_ID}/hostname", "/etc/hostname")) is None


@pytest.mark.parametrize(
    ("state", "request_mount", "problem"),
    [
        (None, "rw", GuardSetupProblem.STATE_NOT_MOUNTED),
        ("ro", None, GuardSetupProblem.REQUEST_NOT_MOUNTED),
        ("rw", "rw", GuardSetupProblem.STATE_WRITABLE),
        ("ro", "ro", GuardSetupProblem.REQUEST_READ_ONLY),
        ("ro", "rw", None),
    ],
)
def test_check_mounts(
    tmp_path: Path, state: str | None, request_mount: str | None, problem: GuardSetupProblem | None
) -> None:
    paths = guard_paths(tmp_path)
    mounts = parse_mountinfo(mountinfo(paths.base, state=state, request=request_mount))
    assert check_mounts(paths, mounts) is problem


def test_request_as_directory_or_symlink(tmp_path: Path) -> None:
    paths = guard_paths(tmp_path)
    mounts = parse_mountinfo(mountinfo(paths.base))
    paths.request.unlink()
    paths.request.mkdir()
    assert check_mounts(paths, mounts) is GuardSetupProblem.REQUEST_IS_DIRECTORY
    paths.request.rmdir()
    paths.request.symlink_to(tmp_path / "elsewhere")
    assert check_mounts(paths, mounts) is GuardSetupProblem.REQUEST_NOT_REGULAR
    paths.request.unlink()
    assert check_mounts(paths, mounts) is GuardSetupProblem.REQUEST_NOT_REGULAR


# --- status.json ---------------------------------------------------------------------------


def test_parse_valid_status() -> None:
    file = parse_status(raw(STATUS))
    assert file.heartbeat_at == HEARTBEAT
    assert file.allowed[1].id is None
    assert file.zfs.datasets[0].compression == "on"


def _problem(raw: bytes) -> GuardStatusProblem:
    with pytest.raises(InvalidStatusError) as caught:
        parse_status(raw)
    return caught.value.problem


@pytest.mark.parametrize(
    ("raw", "problem"),
    [
        (b"", GuardStatusProblem.BAD_JSON),
        (b"{", GuardStatusProblem.BAD_JSON),
        (b'{"protocol":1,"protocol":1}', GuardStatusProblem.BAD_JSON),
        (b'{"protocol":NaN}', GuardStatusProblem.BAD_JSON),
        ('{"name":"ä"}'.encode(), GuardStatusProblem.BAD_JSON),
        (b"[1]", GuardStatusProblem.SCHEMA),
        # Version 1 des Wächters (TwinRaid 0.5.0) schreibt Protokoll 1, Version 2 und 3
        # Protokoll 2; TwinRaid 0.5.5 nimmt nur 3 (Version 4) und 4 (Version 5) an.
        (b'{"protocol":1}', GuardStatusProblem.PROTOCOL_MISMATCH),
        (b'{"protocol":2}', GuardStatusProblem.PROTOCOL_MISMATCH),
        (b'{"protocol":3}', GuardStatusProblem.PROTOCOL_MISMATCH),
        (b'{"protocol":6}', GuardStatusProblem.PROTOCOL_MISMATCH),
        (b'{"protocol":4}', GuardStatusProblem.SCHEMA),
        (b'{"protocol":5}', GuardStatusProblem.SCHEMA),
        (b'{"protocol":true}', GuardStatusProblem.SCHEMA),
    ],
)
def test_status_syntax(raw: bytes, problem: GuardStatusProblem) -> None:
    assert _problem(raw) is problem


def test_duplicate_key_deep_inside_is_rejected() -> None:
    doubled = raw(STATUS).replace(b'"present":true', b'"present":true,"present":false')
    assert _problem(doubled) is GuardStatusProblem.BAD_JSON


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("version", "2"),
        ("version", 1),
        ("heartbeat_at", True),
        ("heartbeat_at", -1),
        ("heartbeat_at", 1.5),
        ("instance", "XYZ"),
        ("error", "unknown_error"),
        ("error_detail", "rm -rf"),
        ("last.order", "start"),
        ("last.result", "rejected"),
        ("last.container", "bad name"),
        ("host.connect", "maybe"),
        ("limits.max_stop_minutes", 500),
        ("limits.min_run_interval_minutes", 5),
        ("target.port", 0),
        ("allowed.0.name", "-dash"),
        ("allowed.0.name", "x" * 129),
        ("allowed.0.id", "abc"),
        ("allowed.0.state", "paused"),
        ("run.stopped.0.id", None),
        ("last_run.reason", "crash"),
        ("last_run.containers.0.result", "restarted"),
        ("zfs.state", "degraded"),
        ("zfs.datasets.0.name", "a/b"),
        ("zfs.datasets.0.compression", "LZ4"),
        ("zfs.self_dataset", "elsewhere"),
        ("seq_exhausted", 0),
        ("extra", 1),
        ("host.extra", 1),
        # Ab Protokoll 2: Ziel, check, Snapshots und Job.
        ("target.key", None),
        ("target.check.result", "ssh said: hello"),
        ("target.check.at", -1),
        ("target.check.summary.deleg", "id-in-use"),
        ("target.check.summary.reserve_percent", 100),
        ("target.check.mirrors.0.state", "mirrored"),
        ("target.check.mirrors.0.newest_guid", 123),
        ("target.check.mirrors.0.newest_guid", "12345678901234567890123"),
        ("target.check.mirrors.0.name", "../etc"),
        ("target.check.mirrors.0.extra", 1),
        ("zfs.datasets.0.base", {"guid": GUID}),
        ("zfs.datasets.0.base.guid", "abc"),
        ("zfs.datasets.0.bookmark", "yes"),
        ("zfs.datasets.0.snapshots", -1),
        ("job.id", 0),
        ("job.state", "running"),
        ("job.result", "maybe"),
        ("job.reason", "permission denied"),
        ("job.snapshot", "other-20261019T115900Z"),
        ("job.snapshot", "twinraid-20261019T115900Z@x"),
        ("job.confirmed", None),
        ("job.confirm_reasons", ["deletions", "many"]),
        ("job.send_ready", "true"),
        ("job.blockers", ["space_low", "rm -rf"]),
        ("job.datasets.0.mode", "partial"),
        ("job.datasets.0.base_type", "clone"),
        ("job.datasets.0.problem", "target-exists"),
        ("job.datasets.0.result", "done"),
        ("job.datasets.0.sent", -5),
        ("job.datasets.0.extra", None),
        ("job.extra", None),
    ],
)
def test_schema_rejects(path: str, value: Any) -> None:  # noqa: ANN401 - beliebiger JSON-Wert
    assert _problem(raw(changed(path, value))) is GuardStatusProblem.SCHEMA


def test_schema_rejects_missing_fields_and_long_lists() -> None:
    data = copy.deepcopy(STATUS)
    del data["zfs"]["self_dataset"]
    assert _problem(raw(data)) is GuardStatusProblem.SCHEMA
    data = copy.deepcopy(STATUS)
    data["allowed"] = [STATUS["allowed"][0]] * 51
    assert _problem(raw(data)) is GuardStatusProblem.SCHEMA
    data = copy.deepcopy(STATUS)
    data["zfs"]["datasets"] = [STATUS["zfs"]["datasets"][0]] * 21
    assert _problem(raw(data)) is GuardStatusProblem.SCHEMA
    data = copy.deepcopy(STATUS)
    data["job"]["datasets"] = [STATUS["job"]["datasets"][0]] * 21
    assert _problem(raw(data)) is GuardStatusProblem.SCHEMA
    data = copy.deepcopy(STATUS)
    data["target"]["check"]["mirrors"] = [STATUS["target"]["check"]["mirrors"][0]] * 21
    assert _problem(raw(data)) is GuardStatusProblem.SCHEMA
    data = copy.deepcopy(STATUS)
    del data["job"]
    assert _problem(raw(data)) is GuardStatusProblem.SCHEMA


def test_protocol_4_has_the_snapshot_interval() -> None:
    """Ab v0.5.3 (Konzept 3.6, F17): der Abstand steht bei Protokoll 4 und 5 in limits."""
    assert parse_status(raw(protocol_4(5))).limits.min_snapshot_interval_minutes == 5
    assert parse_status(raw(protocol_4(1440))).limits.min_snapshot_interval_minutes == 1440
    assert parse_status(raw(STATUS)).limits.min_snapshot_interval_minutes == 30


@pytest.mark.parametrize("interval", [4, 1441, None, "10", True, 10.0])
def test_protocol_4_checks_the_snapshot_interval(interval: Any) -> None:  # noqa: ANN401
    assert _problem(raw(protocol_4(interval))) is GuardStatusProblem.SCHEMA


def test_snapshot_interval_is_required() -> None:
    for data in (protocol_4(), copy.deepcopy(STATUS)):
        del data["limits"]["min_snapshot_interval_minutes"]
        assert _problem(raw(data)) is GuardStatusProblem.SCHEMA


@pytest.mark.parametrize("field", ["snapshot_allowed_at", "probe_allowed_at", "newest_snapshot_at"])
def test_times_are_required(field: str) -> None:
    for data in (protocol_4(), copy.deepcopy(STATUS)):
        target = data["zfs"]["datasets"][1] if field == "newest_snapshot_at" else data
        del target[field]
        assert _problem(raw(data)) is GuardStatusProblem.SCHEMA


def test_protocol_5_fields_must_match_the_protocol() -> None:
    """Ab v0.6.1 (Konzept 3.6, „Protokoll 5“): notify und flash_share nur bei 5, dort Pflicht."""
    assert parse_status(raw(protocol_4())).notify is None
    assert parse_status(raw(STATUS)).notify == "on"
    without = copy.deepcopy(STATUS)
    del without["notify"]
    assert _problem(raw(without)) is GuardStatusProblem.SCHEMA
    without = copy.deepcopy(STATUS)
    del without["host"]["flash_share"]
    assert _problem(raw(without)) is GuardStatusProblem.SCHEMA
    for value in ("on", None):
        with_field = protocol_4()
        with_field["notify"] = value
        assert _problem(raw(with_field)) is GuardStatusProblem.SCHEMA
    with_field = protocol_4()
    with_field["host"]["flash_share"] = "private"
    assert _problem(raw(with_field)) is GuardStatusProblem.SCHEMA


@pytest.mark.parametrize("value", [None, True, "yes", "ON", 1])
def test_notify_has_two_values(value: Any) -> None:  # noqa: ANN401
    assert _problem(raw(changed("notify", value))) is GuardStatusProblem.SCHEMA


def test_the_order_notify_has_its_own_results() -> None:
    last = {"seq": 7, "order": "notify", "container": None, "result": "notified", "at": HEARTBEAT}
    assert parse_status(raw(changed("last", last))).last is not None
    bad: list[dict[str, Any]] = [
        {**last, "container": "twinraid-testcontainer"},
        {**last, "order": "ping"},
        {**last, "order": "stop", "container": "twinraid-testcontainer"},
    ]
    for item in bad:
        assert _problem(raw(changed("last", item))) is GuardStatusProblem.SCHEMA
    old = protocol_4()
    old["last"] = last
    assert _problem(raw(old)) is GuardStatusProblem.SCHEMA


@pytest.mark.parametrize(
    ("value", "shown"), [("exported", True), ("private", False), ("unknown", False)]
)
def test_notice_for_the_exported_flash_share(value: str, shown: bool) -> None:
    notices = evaluate(_observation(changed("host.flash_share", value)), NOW).notices
    assert (StatusNotice.SOURCE_FLASH_SHARE in notices) is shown


@pytest.mark.parametrize("value", [-1, 10**11, "1", True, 1.5])
def test_protocol_4_checks_the_times(value: Any) -> None:  # noqa: ANN401
    for path in ("snapshot_allowed_at", "probe_allowed_at"):
        assert _problem(raw(changed(path, value))) is GuardStatusProblem.SCHEMA


def test_snapshot_interval_in_the_details(tmp_path: Path) -> None:
    paths = guard_paths(tmp_path)
    for data, expected in ((STATUS, 30), (protocol_4(7), 7)):
        paths.status_file.write_bytes(raw(data))
        status = evaluate(read_observation(paths), NOW).status
        assert status.state is GuardState.ACTIVE
        assert status.details is not None
        assert status.details.limits.min_snapshot_interval_minutes == expected


def test_schema_accepts_empty_parts() -> None:
    """Ohne Job, ohne check und ohne Snapshots (gerade gestartet, Groß nie gefragt)."""
    data = changed("job", None)
    data["target"]["check"] = None
    data["zfs"]["datasets"][0].update(
        snapshots=None, oldest_snapshot_at=None, base=None, bookmark=None
    )
    assert parse_status(raw(data)).job is None
    unreachable = changed(
        "target.check", {"at": HEARTBEAT, "result": "unreachable", "summary": None, "mirrors": []}
    )
    file = parse_status(raw(unreachable))
    assert file.target.check is not None
    assert file.target.check.result is GuardCheckResult.UNREACHABLE


# --- Lesen ---------------------------------------------------------------------------------


def test_read_without_mounts(tmp_path: Path) -> None:
    paths = guard_paths(tmp_path, mount_line(20, "/", "/"))
    observation = read_observation(paths)
    assert observation.mounted is False
    assert evaluate(observation, NOW).status.state is GuardState.NOT_MOUNTED


def test_read_valid_status(tmp_path: Path) -> None:
    paths = guard_paths(tmp_path)
    paths.status_file.write_bytes(raw(STATUS))
    observation = read_observation(paths)
    assert observation.file is not None
    assert observation.own_id == OWN_ID
    assert observation.last_heartbeat == HEARTBEAT
    assert evaluate(observation, NOW).status.state is GuardState.ACTIVE


def test_read_missing_status_keeps_the_last_heartbeat(tmp_path: Path) -> None:
    paths = guard_paths(tmp_path)
    observation = read_observation(paths, last_heartbeat=HEARTBEAT - 100)
    report = evaluate(observation, NOW)
    assert report.status.state is GuardState.INACTIVE
    assert report.status.heartbeat_at == datetime.fromtimestamp(HEARTBEAT - 100, UTC)
    # Ohne früheren Herzschlag gibt es auch kein „seit“.
    assert evaluate(read_observation(paths), NOW).status.heartbeat_at is None


def _read_problem(paths: GuardPaths) -> GuardStatusProblem | None:
    return read_observation(paths).status_problem


def test_status_file_attacks(tmp_path: Path) -> None:
    paths = guard_paths(tmp_path)
    target = tmp_path / "elsewhere.json"
    target.write_bytes(raw(STATUS))
    paths.status_file.symlink_to(target)
    assert _read_problem(paths) is GuardStatusProblem.NOT_REGULAR
    paths.status_file.unlink()
    # Ein FIFO darf das Lesen nicht blockieren (O_NONBLOCK).
    os.mkfifo(paths.status_file)
    assert _read_problem(paths) is GuardStatusProblem.NOT_REGULAR
    paths.status_file.unlink()
    paths.status_file.mkdir()
    assert _read_problem(paths) is GuardStatusProblem.NOT_REGULAR
    paths.status_file.rmdir()
    paths.status_file.write_bytes(b" " * (MAX_STATUS_BYTES + 1))
    assert _read_problem(paths) is GuardStatusProblem.TOO_LARGE
    paths.status_file.write_bytes(raw(STATUS) + b" " * (MAX_STATUS_BYTES - len(raw(STATUS))))
    assert _read_problem(paths) is None
    paths.status_file.chmod(0)
    if os.geteuid() != 0:
        assert _read_problem(paths) is GuardStatusProblem.UNREADABLE


def test_invalid_status_keeps_the_last_heartbeat(tmp_path: Path) -> None:
    paths = guard_paths(tmp_path)
    paths.status_file.write_bytes(b"{")
    report = evaluate(read_observation(paths, last_heartbeat=HEARTBEAT), NOW)
    assert report.status.state is GuardState.INVALID_STATUS
    assert report.status.status_problem is GuardStatusProblem.BAD_JSON
    assert report.status.heartbeat_at == datetime.fromtimestamp(HEARTBEAT, UTC)
    assert report.status.details is None
    assert report.notices == ()


def test_misconfigured_wins_over_a_valid_status(tmp_path: Path) -> None:
    base = tmp_path / "source-guard"
    paths = guard_paths(tmp_path, mountinfo(base, state="rw"))
    paths.status_file.write_bytes(raw(STATUS))
    report = evaluate(read_observation(paths), NOW)
    assert report.status.state is GuardState.MISCONFIGURED
    assert report.status.setup_problem is GuardSetupProblem.STATE_WRITABLE
    # Die Daten eines frischen Status bleiben sichtbar.
    assert report.status.details is not None
    paths.status_file.unlink()
    assert evaluate(read_observation(paths), NOW).status.state is GuardState.MISCONFIGURED


def test_directory_case(tmp_path: Path) -> None:
    """Docker legte ein Verzeichnis an: Hinweis „Wächter starten, dann TwinRaid neu starten“."""
    paths = guard_paths(tmp_path)
    paths.request.unlink()
    paths.request.mkdir()
    status = evaluate(read_observation(paths), NOW).status
    assert status.state is GuardState.MISCONFIGURED
    assert status.setup_problem is GuardSetupProblem.REQUEST_IS_DIRECTORY


# --- Auswertung ----------------------------------------------------------------------------


def _observation(data: dict[str, Any], own_id: str | None = OWN_ID) -> GuardObservation:
    file = parse_status(raw(data))
    return GuardObservation(
        mounted=True, file=file, last_heartbeat=file.heartbeat_at, own_id=own_id
    )


def test_active_status_details() -> None:
    report = evaluate(_observation(STATUS), NOW)
    status = report.status
    assert status.state is GuardState.ACTIVE
    assert status.heartbeat_age_seconds == 4
    details = status.details
    assert details is not None
    assert [item.name for item in details.allowed] == ["twinraid-testcontainer", "stopped-one"]
    assert details.allowed[1].state is GuardContainerState.MISSING
    assert details.run is not None
    assert details.run.stopped == ("twinraid-testcontainer",)
    assert details.run.max_deadline == datetime.fromtimestamp(HEARTBEAT + 1140, UTC)
    assert details.last_run is not None
    assert details.last_run.reason is GuardRunEnd.DEADMAN_HEARTBEAT
    assert details.zfs.pool_available == 900
    assert details.target_configured is True
    assert details.rejected_count == 2
    assert report.notices == ()
    # Die ID des Containers geht nie an die Oberfläche.
    assert OTHER_ID not in status.model_dump_json()


@pytest.mark.parametrize(("offset", "state"), [(30, GuardState.ACTIVE), (31, GuardState.INACTIVE)])
def test_heartbeat_age_limit(offset: int, state: GuardState) -> None:
    data = changed("heartbeat_at", int(NOW.timestamp()) - offset)
    status = evaluate(_observation(data), NOW).status
    assert status.state is state
    if state is GuardState.INACTIVE:
        # Von einem veralteten Status bleibt nur der Zeitpunkt.
        assert status.details is None
        assert status.heartbeat_age_seconds is None
        assert status.heartbeat_at == datetime.fromtimestamp(int(NOW.timestamp()) - offset, UTC)


def test_heartbeat_in_the_future() -> None:
    soon = evaluate(_observation(changed("heartbeat_at", int(NOW.timestamp()) + 30)), NOW)
    assert soon.status.state is GuardState.ACTIVE
    assert soon.status.heartbeat_age_seconds == 0
    later = evaluate(_observation(changed("heartbeat_at", int(NOW.timestamp()) + 31)), NOW)
    assert later.status.state is GuardState.INVALID_STATUS
    assert later.status.status_problem is GuardStatusProblem.HEARTBEAT_FUTURE


def test_guard_error() -> None:
    data = changed("error", "config_invalid")
    data["error_detail"] = "bad_value"
    data["config_line"] = 7
    status = evaluate(_observation(data), NOW).status
    assert status.state is GuardState.ERROR
    assert status.error is GuardError.CONFIG_INVALID
    assert status.error_detail is GuardErrorDetail.BAD_VALUE
    assert status.config_line == 7
    assert status.details is not None
    # Die Zeile gilt nur für config_invalid.
    other = changed("error", "docker_unavailable")
    other["config_line"] = 3
    assert evaluate(_observation(other), NOW).status.config_line is None


def test_notices_only_from_a_fresh_status() -> None:
    host = {"connect": "present", "flash_backup": "active", "flash_share": "private"}
    data = changed("host", host)
    data["allowed"][0]["id"] = OWN_ID
    fresh = evaluate(_observation(data), NOW)
    assert fresh.notices == (
        StatusNotice.SOURCE_CONNECT_PLUGIN,
        StatusNotice.SOURCE_FLASH_BACKUP,
        StatusNotice.SOURCE_GUARD_ALLOWS_SELF,
    )
    assert evaluate(_observation(data, own_id=None), NOW).notices == fresh.notices[:2]
    data["heartbeat_at"] = int(NOW.timestamp()) - 60
    assert evaluate(_observation(data), NOW).notices == ()


@pytest.mark.parametrize(("interval", "notice"), [(5, True), (29, True), (30, False), (60, False)])
def test_notice_for_a_test_value_of_the_snapshot_interval(interval: int, notice: bool) -> None:
    """Ab v0.5.3 (F17): ein Abstand unter 30 min ist ein Testwert, der nicht liegen bleiben soll."""
    notices = evaluate(_observation(protocol_4(interval)), NOW).notices
    assert (StatusNotice.SOURCE_SNAPSHOT_INTERVAL_TEST in notices) is notice


def test_no_interval_notice_with_the_default() -> None:
    assert (
        StatusNotice.SOURCE_SNAPSHOT_INTERVAL_TEST
        not in evaluate(_observation(STATUS), NOW).notices
    )


def test_own_container_in_allowed() -> None:
    """Für die eigene ID schickt der Worker nie stop (Konzept 3.6); sie steht nicht im Status."""
    data = copy.deepcopy(STATUS)
    data["allowed"][0]["id"] = OWN_ID
    name = data["allowed"][0]["name"]
    report = evaluate(_observation(data), NOW)
    assert report.own_allowed == frozenset({name})
    assert OWN_ID not in report.status.model_dump_json()
    assert evaluate(_observation(data, own_id=None), NOW).own_allowed == frozenset()
    data["allowed"][0]["id"] = "0" * 64
    assert evaluate(_observation(data), NOW).own_allowed == frozenset()


async def test_real_source_guard_logs_only_codes(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    paths = guard_paths(tmp_path)
    now = [NOW]
    guard = RealSourceGuard(paths, clock=lambda: now[0])
    assert guard.report().status.state is GuardState.INACTIVE
    caplog.set_level(logging.INFO, logger="twinraid.integrations.source_guard")
    data = changed("error", "config_invalid")
    data["error_detail"] = "allow_contains_twinraid"
    paths.status_file.write_bytes(raw(data))
    await guard.refresh()
    await guard.refresh()
    assert guard.report().status.state is GuardState.ERROR
    paths.status_file.unlink()
    await guard.refresh()
    status = guard.report().status
    assert status.state is GuardState.INACTIVE
    assert status.heartbeat_at == datetime.fromtimestamp(HEARTBEAT, UTC)
    messages = [record.getMessage() for record in caplog.records]
    assert messages == [
        "source guard: error config_invalid allow_contains_twinraid",
        "source guard: inactive",
    ]
    assert "twinraid-testcontainer" not in caplog.text
    assert "twinraidtest" not in caplog.text


async def test_real_source_guard_survives_read_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    guard = RealSourceGuard(guard_paths(tmp_path), clock=lambda: NOW)

    def broken(*_args: object) -> GuardObservation:
        raise RuntimeError("boom")

    monkeypatch.setattr("twinraid.integrations.source_guard.read_observation", broken)
    await guard.refresh()
    assert guard.report().status.state is GuardState.INACTIVE


async def test_evaluated_when_asked() -> None:
    """Das Alter des Herzschlags gilt für den Zeitpunkt von get_status, nicht des Lesens."""
    now = [NOW]
    guard = RealSourceGuard(GuardPaths(), clock=lambda: now[0])
    guard._observation = _observation(STATUS)
    assert guard.report().status.heartbeat_age_seconds == 4
    now[0] = NOW + timedelta(seconds=27)
    assert guard.report().status.state is GuardState.INACTIVE


# --- Eine Sekunde Sicherheit (Konzept 3.6, ab v0.5.5) ---------------------------------------

TIME_FIELDS = ("run_allowed_at", "snapshot_allowed_at", "probe_allowed_at")


def _reported(accept: datetime) -> tuple[int, int]:
    """Was der Wächter für eine Frist meldet, die er ab accept annimmt.

    Er rechnet NOW + Frist - UP mit getrennt und auf ganze Sekunden gelesener Uhr und
    Laufzeit: abwechselnd die ganze Sekunde vor accept und die danach.
    """
    low = math.floor(accept.timestamp())
    return low, low + 1


def _blocked_until(field: str, report: GuardReport, now: datetime) -> datetime | None:
    """Bis wann der Worker Sync bzw. Probelauf sperrt und was die Kachel nennt."""
    details = report.status.details
    assert details is not None
    if field == "run_allowed_at":
        return pause_allowed_at(details.run_allowed_at, now)
    if field == "snapshot_allowed_at":
        return snapshot_allowed_at(details, now)
    return probe_allowed_at(details, now)


@pytest.mark.parametrize("field", TIME_FIELDS)
@pytest.mark.parametrize("offset", [-0.5, 0.5])
@pytest.mark.parametrize("first", [0, 1])
def test_guard_times_jitter_over_a_minute(field: str, offset: float, first: int) -> None:
    """Zwei Status im Abstand von 1 s über eine Minutengrenze, in beiden Reihenfolgen: Die
    genannte Zeit bleibt gleich und ist frühestens dann frei, wenn der Wächter annimmt."""
    accept = NOW + timedelta(minutes=10, seconds=offset)
    values = _reported(accept)
    guard = RealSourceGuard(GuardPaths(), clock=lambda: NOW)
    shown: set[datetime | None] = set()
    reports: list[GuardReport] = []
    for index in range(6):
        guard._observation = _observation(changed(field, values[(first + index) % 2]))
        report = guard.report()
        reports.append(report)
        shown.add(_blocked_until(field, report, NOW))
    assert len(shown) == 1
    (until,) = shown
    assert until is not None
    assert until >= accept
    if field != "probe_allowed_at":
        assert until.second == 0
    for report in reports:
        assert _blocked_until(field, report, accept - timedelta(milliseconds=1)) is not None
        assert _blocked_until(field, report, until) is None


@pytest.mark.parametrize("offset", [-0.5, 0.5])
def test_without_the_margin_the_minute_would_be_too_early(offset: float) -> None:
    """Ohne die Sekunde läge die frühere der beiden gemeldeten Zeiten vor accept, und bei
    offset 0.5 spränge die genannte Minute (Befund vom 22.11.2026)."""
    accept = NOW + timedelta(minutes=10, seconds=offset)
    raw_times = [datetime.fromtimestamp(value, UTC) for value in _reported(accept)]
    assert min(raw_times) < accept
    minutes = {pause_allowed_at(value, NOW) for value in raw_times}
    assert len(minutes) == (2 if offset > 0 else 1)


def test_guard_time_margin_follows_the_guard() -> None:
    now = [NOW]
    guard = RealSourceGuard(GuardPaths(), clock=lambda: now[0])
    base = int(NOW.timestamp()) + 600

    def shown(value: int | None) -> datetime | None:
        guard._observation = _observation(changed("probe_allowed_at", value))
        details = guard.report().status.details
        assert details is not None
        return details.probe_allowed_at

    def at(seconds: int) -> datetime:
        return datetime.fromtimestamp(seconds, UTC)

    assert shown(base) == at(base + 1)
    # Der Nachbarwert und bis zu 2 s darunter ändern nichts.
    assert shown(base + 1) == at(base + 1)
    assert shown(base - 1) == at(base + 1)
    # Eine spätere Frist gilt sofort, eine um mehr als 2 s frühere ebenso.
    assert shown(base + 2) == at(base + 3)
    assert shown(base - 2) == at(base - 1)
    # Ohne frischen Status bleibt der Wert gemerkt.
    now[0] = NOW + timedelta(seconds=60)
    assert guard.report().status.details is None
    now[0] = NOW
    assert shown(base - 3) == at(base - 1)
    # Fehlt die Zeit im Status, ist sie vergessen.
    assert shown(None) is None
    assert shown(base - 3) == at(base - 2)
    # Die drei Zeiten sind unabhängig voneinander; evaluate() selbst bleibt beim Wert des
    # Wächters.
    data = changed("run_allowed_at", base)
    data["snapshot_allowed_at"] = base + 100
    guard._observation = _observation(data)
    details = guard.report().status.details
    assert details is not None
    assert details.run_allowed_at == at(base + 1)
    assert details.snapshot_allowed_at == at(base + 101)
    raw_details = evaluate(_observation(data), NOW).status.details
    assert raw_details is not None
    assert raw_details.run_allowed_at == at(base)


# --- Feste Listen wie in source-guard.sh ---------------------------------------------------


def _script() -> str:
    return SCRIPT.read_text()


def _values(enum: type[StrEnum]) -> set[str]:
    return {item.value for item in enum}


def test_error_codes_match_the_script() -> None:
    text = _script()
    errors = set(re.findall(r"\b(?:CONFIG_ERROR|REQUEST_ERROR|ERROR)=([a-z_]+)", text))
    errors |= set(re.findall(r"layout_fail ([a-z_]+) [a-z_]+", text))
    assert errors == _values(GuardError)
    details = set(re.findall(r"config_fail ([a-z_]+)", text))
    details |= set(re.findall(r"layout_fail [a-z_]+ ([a-z_]+)", text))
    details |= set(re.findall(r"\b(?:REQUEST_DETAIL|RUNTIME_ERROR)=([a-z_]+)", text))
    assert details == _values(GuardErrorDetail)


def test_order_codes_match_the_script() -> None:
    text = _script()
    match = re.search(r"^readonly ORDER_RE='.*?\(\(([a-z|]+)\)\|stop ", text, re.MULTILINE)
    assert match is not None
    assert "|notify (" in text
    assert {*match.group(1).split("|"), "stop", "notify"} == _values(GuardOrder)
    results = set(re.findall(r"\bRESULT=([a-z_]+)", text))
    blocking = re.search(r"\n    ([a-z_ |]+)\)\n      RESULT=\"\$\{blocking\}\"", text)
    assert blocking is not None
    results |= {item.strip() for item in blocking.group(1).split("|")}
    assert results == _values(GuardOrderResult)


def test_run_codes_match_the_script() -> None:
    text = _script()
    assert set(re.findall(r"close_run ([a-z_]+)", text)) == _values(GuardRunEnd)
    assert set(re.findall(r"\bresult=([a-z_]+)", text)) == _values(GuardRestart)
    states = set(re.findall(r"ALLOWED_STATES\[i\]=([a-z_]+)", text))
    states |= set(re.findall(r"ALLOWED_STATES\+=\(([a-z_]+)\)", text))
    assert states == _values(GuardContainerState)


def test_zfs_codes_match_the_script() -> None:
    text = _script()
    assert set(re.findall(r"\bZFS_STATE=([a-z_]+)", text)) == _values(GuardZfsState)
    assert set(re.findall(r"\bSELF_DATASET_STATE=([a-z_]+)", text)) == _values(GuardSelfDataset)


def _function(text: str, name: str) -> str:
    start = text.index(f"\n{name}() {{\n")
    return text[start : text.index("\n}\n", start)]


def test_job_codes_match_the_script() -> None:
    text = _script()
    states = set(re.findall(r'\bJOB_STATE="?([a-z_]+)"?', text))
    assert states == _values(GuardJobState)
    results = set(re.findall(r"\bJOB_RESULT=([a-z_]+)", text))
    results |= set(re.findall(r"\bfallback=([a-z_]+)", text))
    assert results == _values(GuardJobResult)
    ssh_codes = set(re.findall(r"\bSSH_CODE=([a-z_]+)", text))
    refusals = re.search(r"^readonly SEND_REFUSALS=\(([^)]*)\)", text, re.MULTILINE)
    assert refusals is not None
    reasons = set(re.findall(r"\bJOB_REASON=([a-z_]+)", text)) | ssh_codes
    reasons |= {item.replace("-", "_") for item in refusals.group(1).split()}
    assert reasons == _values(GuardJobReason)


def test_check_codes_match_the_script() -> None:
    text = _script()
    results = set(re.findall(r"\bCHECK_RESULT=([a-z_]+)", text))
    results |= set(re.findall(r"\bSSH_CODE=([a-z_]+)", text))
    assert results == _values(GuardCheckResult)


def test_prepare_and_send_codes_match_the_script() -> None:
    text = _script()
    problems = set(re.findall(r"\bJD_PROBLEM\[i\]=([a-z_]+)", text))
    assert problems == _values(GuardDatasetProblem)
    blockers = set(re.findall(r"\bJOB_BLOCKERS\+=\(([a-z_]+)\)", text))
    blockers |= set(re.findall(r"add_unique JOB_BLOCKERS ([a-z_]+)", text))
    assert blockers | problems == _values(GuardBlocker)
    reasons = set(re.findall(r"add_unique JOB_CONFIRM_REASONS ([a-z_]+)", text))
    assert reasons == _values(GuardConfirmReason)
    send = _function(text, "child_send")
    results = set(re.findall(r"\bJD_RESULT\[i\]=([a-z_]+)", send))
    # JD_RESULT[i]="${JOB_RESULT}" übernimmt das Ergebnis des gescheiterten Datasets.
    assert 'JD_RESULT[i]="${JOB_RESULT}"' in send
    results |= set(re.findall(r"\bJOB_RESULT=([a-z_]+)", send)) - {"ok"}
    assert results == _values(GuardDatasetResult)


def test_details_of_protocol_5() -> None:
    """Ziel, check, Job und Snapshots je Dataset kommen aus dem Status; GUIDs nicht."""
    details = evaluate(_observation(STATUS), NOW).status.details
    assert details is not None
    assert (details.version, details.protocol, details.notify) == (6, 5, True)
    # Ab Protokoll 4 rechnet der Wächter beide Grenzen und nennt den neuesten Snapshot.
    assert details.snapshot_allowed_at == datetime.fromtimestamp(HEARTBEAT + 600, UTC)
    assert details.probe_allowed_at is None
    assert details.zfs.datasets[0].newest_snapshot_at == datetime.fromtimestamp(
        HEARTBEAT - 1200, UTC
    )
    assert details.instance == "0123456789abcdef"
    assert details.last_seq == 7
    assert details.last_order is not None
    assert (details.last_order.seq, details.last_order.result) == (7, GuardOrderResult.STOPPED)
    assert (details.target_key, details.target_known_host) == (True, True)
    dataset = details.zfs.datasets[0]
    assert dataset.snapshots == 4
    assert dataset.oldest_snapshot_at == datetime.fromtimestamp(HEARTBEAT - 500000, UTC)
    assert dataset.base_created_at == datetime.fromtimestamp(HEARTBEAT - 90000, UTC)
    assert dataset.bookmark is True
    check = details.target_check
    assert check is not None
    assert check.result is GuardCheckResult.OK
    assert check.summary is not None
    assert check.summary.available == 10**12
    assert [mirror.state for mirror in check.mirrors] == ["mirror", "absent"]
    assert check.mirrors[0].newest_received == datetime.fromtimestamp(HEARTBEAT - 89000, UTC)
    job = details.job
    assert job is not None
    assert job.open is True
    assert job.state is GuardJobState.AWAITING_CONFIRM
    assert job.confirm_reasons == (GuardConfirmReason.DELETIONS,)
    assert job.datasets[0].deleted == 1200
    assert job.datasets[1].mode == "full"
    # GUIDs braucht nur der Wächter; sie gelangen nie in den Status von TwinRaid.
    assert GUID not in details.model_dump_json()


def test_details_without_job_and_check() -> None:
    data = changed("job", None)
    data["target"]["check"] = None
    details = evaluate(_observation(data), NOW).status.details
    assert details is not None
    assert (details.job, details.target_check) == (None, None)


# --- Hinweis source_base_hold_missing (Konzept 3.6, „Lesen in TwinRaid“, ab v0.5.2) ---------

NEW_GUID = "9876543210987654321"


def _sent_job(data: dict[str, Any], result: str = "ok") -> None:
    """Der Job hat twinraidtest gesendet; sein Snapshot ist jünger als die gehaltene Basis."""
    job = data["job"]
    job["state"], job["result"] = "done", "ok"
    job["deadline"] = None
    job["datasets"][0]["result"] = result


def _mirror_newer(data: dict[str, Any], created: int) -> None:
    mirror = data["target"]["check"]["mirrors"][0]
    mirror["newest_guid"], mirror["newest_created"] = NEW_GUID, created


def _candidates(data: dict[str, Any]) -> frozenset[str]:
    return hold_missing(parse_status(raw(data)))


def test_hold_is_fine_by_default() -> None:
    assert _candidates(copy.deepcopy(STATUS)) == frozenset()


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        # Gehaltene Basis älter als der Snapshot des Jobs: Hold am neuen gescheitert.
        ({"guid": GUID, "created_at": HEARTBEAT - 90000}, {"twinraidtest"}),
        (None, {"twinraidtest"}),
        # Der Hold sitzt am gesendeten Snapshot.
        ({"guid": NEW_GUID, "created_at": HEARTBEAT - 60}, set()),
    ],
)
def test_hold_from_the_job(base: dict[str, Any] | None, expected: set[str]) -> None:
    data = copy.deepcopy(STATUS)
    _sent_job(data)
    # Der letzte check stammt noch aus prepare und kennt den gesendeten Snapshot nicht.
    data["zfs"]["datasets"][0]["base"] = base
    assert _candidates(data) == expected


def test_not_sent_datasets_do_not_count() -> None:
    data = copy.deepcopy(STATUS)
    _sent_job(data, result="skipped")
    assert _candidates(data) == frozenset()


@pytest.mark.parametrize(
    ("base", "mirror_created", "expected"),
    [
        # Nach einem Probelauf ist der Job ersetzt; der check kennt den gesendeten Snapshot.
        ({"guid": GUID, "created_at": HEARTBEAT - 90000}, HEARTBEAT - 60, {"twinraidtest"}),
        # Test 5b: Dataset auf Klein neu angelegt, keine gehaltene Basis.
        (None, HEARTBEAT - 60, {"twinraidtest"}),
        # Nach einem erfolgreichen Sync: check noch aus dessen prepare, Basis neuer.
        ({"guid": GUID, "created_at": HEARTBEAT - 30}, HEARTBEAT - 90000, set()),
        # Basis ist der neueste Snapshot des Spiegels.
        ({"guid": NEW_GUID, "created_at": HEARTBEAT - 60}, HEARTBEAT - 60, set()),
    ],
)
def test_hold_from_the_last_check(
    base: dict[str, Any] | None, mirror_created: int, expected: set[str]
) -> None:
    data = copy.deepcopy(STATUS)
    data["job"] = None
    data["zfs"]["datasets"][0]["base"] = base
    _mirror_newer(data, mirror_created)
    assert _candidates(data) == expected


@pytest.mark.parametrize(
    "change",
    ["check_failed", "no_check", "absent", "not_present", "no_guid"],
)
def test_hold_needs_a_mirror_and_a_dataset(change: str) -> None:
    data = copy.deepcopy(STATUS)
    data["job"] = None
    data["zfs"]["datasets"][0]["base"] = None
    _mirror_newer(data, HEARTBEAT - 60)
    mirror = data["target"]["check"]["mirrors"][0]
    match change:
        case "check_failed":
            data["target"]["check"] = {
                "at": HEARTBEAT,
                "result": "unreachable",
                "summary": None,
                "mirrors": [],
            }
        case "no_check":
            data["target"]["check"] = None
        case "absent":
            mirror.update(state="absent", newest_guid=None, newest_created=None)
        case "not_present":
            data["zfs"]["datasets"][0]["present"] = False
        case "no_guid":
            mirror["newest_guid"] = None
    assert _candidates(data) == frozenset()


def test_hold_notice_waits_60_seconds() -> None:
    """Der Wächter liest ZFS nur alle 30 s; kurz nach dem Senden steht die Basis noch alt."""
    delay = HoldNoticeDelay()
    names = frozenset({"twinraidtest"})
    assert delay.confirmed(names, NOW) == frozenset()
    later = NOW + timedelta(seconds=HOLD_NOTICE_SECONDS - 1)
    assert delay.confirmed(names, later) == frozenset()
    assert delay.confirmed(names, NOW + timedelta(seconds=HOLD_NOTICE_SECONDS)) == names
    # Eine Unterbrechung beginnt von vorn.
    assert delay.confirmed(frozenset(), NOW + timedelta(seconds=61)) == frozenset()
    assert delay.confirmed(names, NOW + timedelta(seconds=62)) == frozenset()


async def test_real_source_guard_reports_the_hold_notice(tmp_path: Path) -> None:
    paths = guard_paths(tmp_path)
    data = copy.deepcopy(STATUS)
    _sent_job(data)
    paths.status_file.write_bytes(raw(data))
    now = [NOW]
    guard = RealSourceGuard(paths, clock=lambda: now[0])
    await guard.refresh()
    first = guard.report()
    assert StatusNotice.SOURCE_BASE_HOLD_MISSING not in first.notices
    now[0] = NOW + timedelta(seconds=HOLD_NOTICE_SECONDS)
    data["heartbeat_at"] = int(now[0].timestamp())
    paths.status_file.write_bytes(raw(data))
    await guard.refresh()
    report = guard.report()
    assert StatusNotice.SOURCE_BASE_HOLD_MISSING in report.notices
    assert report.status.details is not None
    flags = {d.name: d.base_hold_missing for d in report.status.details.zfs.datasets}
    assert flags == {"twinraidtest": True, "dokumente": False}


def test_details_of_protocol_4() -> None:
    """Version 5 arbeitet weiter; Benachrichtigungen gibt es dort nicht (None)."""
    details = evaluate(_observation(protocol_4()), NOW).status.details
    assert details is not None
    assert (details.version, details.protocol, details.notify) == (5, 4, None)
    assert details.snapshot_allowed_at == datetime.fromtimestamp(HEARTBEAT + 600, UTC)


# --- Während docker stop (ab v0.5.5, Konzept 3.6) ------------------------------------------


def _stale(age: int, data: dict[str, Any] | None = None) -> GuardObservation:
    return _observation(changed("heartbeat_at", int(NOW.timestamp()) - age) | (data or {}))


@pytest.mark.parametrize(
    ("since", "age", "state"),
    [
        # stop vor 50 s, Herzschlag 55 s alt (5 s vor dem Auftrag): noch aktiv.
        (50, 55, GuardState.ACTIVE),
        # Grenze: stop_timeout 60 s + 15 s + 30 s = 105 s nach dem Auftrag.
        (105, 106, GuardState.ACTIVE),
        (106, 107, GuardState.INACTIVE),
        # Herzschlag mehr als 30 s älter als der Auftrag: der Wächter lief schon vorher nicht.
        (10, 41, GuardState.INACTIVE),
        (10, 40, GuardState.ACTIVE),
    ],
)
def test_stop_keeps_the_guard_active(since: int, age: int, state: GuardState) -> None:
    status = evaluate(_stale(age), NOW, NOW - timedelta(seconds=since)).status
    assert status.state is state
    assert status.stopping is (state is GuardState.ACTIVE)
    if state is GuardState.ACTIVE:
        assert status.details is not None
        assert status.heartbeat_age_seconds == age


def test_stop_grace_uses_the_stop_timeout_from_the_status() -> None:
    data = changed("heartbeat_at", int(NOW.timestamp()) - 200)
    data["limits"]["stop_timeout_seconds"] = 200
    since = NOW - timedelta(seconds=170)
    assert evaluate(_observation(data), NOW, since).status.state is GuardState.ACTIVE
    assert evaluate(_stale(200), NOW, since).status.state is GuardState.INACTIVE


def test_without_open_stop_it_stays_at_30_seconds() -> None:
    assert evaluate(_stale(31), NOW).status.state is GuardState.INACTIVE
    status = evaluate(_stale(4), NOW).status
    assert (status.state, status.stopping) == (GuardState.ACTIVE, False)


def test_open_stop_does_not_hide_errors() -> None:
    data = changed("error", "docker_unavailable")
    data["heartbeat_at"] = int(NOW.timestamp()) - 50
    status = evaluate(_observation(data), NOW, NOW - timedelta(seconds=40)).status
    assert status.state is GuardState.ERROR
    assert status.stopping is False


async def test_real_source_guard_uses_the_open_stop(tmp_path: Path) -> None:
    stops = StopWindow()
    paths = guard_paths(tmp_path)
    paths.status_file.write_bytes(raw(changed("heartbeat_at", int(NOW.timestamp()) - 50)))
    guard = RealSourceGuard(paths, clock=lambda: NOW, stops=stops)
    await guard.refresh()
    assert guard.report().status.state is GuardState.INACTIVE
    stops.open(NOW - timedelta(seconds=40))
    status = guard.report().status
    assert (status.state, status.stopping) == (GuardState.ACTIVE, True)
    stops.close()
    assert guard.report().status.state is GuardState.INACTIVE


async def test_reader_closes_an_answered_stop(tmp_path: Path) -> None:
    """Ab v0.6.0: Der Leser beendet einen beantworteten stop erst mit einem Status, dessen
    Herzschlag nicht älter ist als die Antwort (Konzept 3.6, „Während docker stop“)."""
    stops = StopWindow()
    paths = guard_paths(tmp_path)
    old = int(NOW.timestamp()) - 50
    paths.status_file.write_bytes(raw(changed("heartbeat_at", old)))
    guard = RealSourceGuard(paths, clock=lambda: NOW, stops=stops)
    await guard.refresh()
    stops.open(NOW - timedelta(seconds=40))
    stops.answered(NOW - timedelta(seconds=1))
    # Noch der alte Status: aktiv mit „Container wird angehalten“, nicht „nicht aktiv“.
    await guard.refresh()
    status = guard.report().status
    assert (status.state, status.stopping) == (GuardState.ACTIVE, True)
    paths.status_file.write_bytes(raw(changed("heartbeat_at", int(NOW.timestamp()) - 1)))
    await guard.refresh()
    assert stops.since is None
    status = guard.report().status
    assert (status.state, status.stopping) == (GuardState.ACTIVE, False)
