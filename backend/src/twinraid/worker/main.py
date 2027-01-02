"""Startpunkt des Worker-Prozesses (twinraid-worker)."""

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Callable
from pathlib import Path

from twinraid.config import ConfigError, TwinRaidConfig, load_config
from twinraid.integrations.factory import BackgroundTask, build_integrations
from twinraid.integrations.wol import BroadcastError, WolTarget, resolve_wol_target
from twinraid.shared import runtime
from twinraid.shared.actions import ActionName
from twinraid.shared.datadirs import DataPaths
from twinraid.shared.logs import configure_logging, warn_if_mock
from twinraid.shared.mode import RunMode, RunModeError, resolve_run_mode
from twinraid.shared.passwords import PasswordStore
from twinraid.sync.coordinator import SyncCoordinator
from twinraid.sync.schedule import ScheduleState
from twinraid.worker.action_log import ActionLog
from twinraid.worker.actions import ActionCoordinator
from twinraid.worker.auto_shutdown import AutoShutdown
from twinraid.worker.handler import CommandHandler
from twinraid.worker.monitor import StatusMonitor
from twinraid.worker.notifier import Notifier
from twinraid.worker.password_check import PasswordCheck
from twinraid.worker.scheduler import Scheduler
from twinraid.worker.server import SocketPathError, WorkerServer
from twinraid.worker.sync_history import SyncHistory

logger = logging.getLogger("twinraid.worker")

EXIT_STARTUP_ERROR = 2
HEARTBEAT_INTERVAL_SECONDS = 10.0
HEARTBEAT_FILE = "worker.heartbeat"


def main() -> int:
    # Der Worker legt nie Dateien an, die Gruppe oder andere lesen dürfen.
    os.umask(0o077)
    configure_logging("worker")
    env = os.environ
    try:
        mode = resolve_run_mode(env)
        allowed_uid = runtime.web_uid(env)
    except (RunModeError, runtime.RuntimeSettingError) as exc:
        logger.error("%s", exc)
        return EXIT_STARTUP_ERROR
    warn_if_mock(logger, mode)

    config_path = runtime.config_path(env)
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        logger.error("%s", exc.render())
        return EXIT_STARTUP_ERROR

    try:
        wol = wake_on_lan(config, mode)
    except BroadcastError as exc:
        logger.error("%s", exc)
        return EXIT_STARTUP_ERROR

    paths = DataPaths(runtime.data_dir(env))
    password_check = PasswordCheck(PasswordStore(paths.password_file))
    integrations = build_integrations(mode, config, paths, runtime.mock_flag_dir(env), wol)
    monitor = StatusMonitor(
        integrations.status, changes=integrations.status_changed, config_path=config_path
    )
    action_log = ActionLog(paths.action_log)
    history = SyncHistory(paths.sync_history)
    # Probelauf und Sync (ab v0.5.1): eigene Ressource „Sync“; „Kopierjob läuft“ kommt von hier.
    sync = SyncCoordinator(
        integrations.guard_channel,
        integrations.source_guard,
        monitor,
        config,
        mode,
        action_log,
        history,
    )
    actions = ActionCoordinator(
        integrations.control,
        monitor,
        sync,
        config,
        mode,
        action_log,
        tour_active=integrations.tour_active,
    )
    actions.attach_sync(sync)
    sync.attach(actions)
    # Ab v0.6.0: automatisches Herunterfahren (Konzept 4.2) und Zeitplan (Konzept 4.8).
    auto_shutdown = AutoShutdown(config, mode, monitor)
    auto_shutdown.attach(actions, sync)
    actions.attach_auto_shutdown(auto_shutdown)
    sync.attach_marks(auto_shutdown)
    scheduler = Scheduler(
        config,
        mode,
        sync,
        lambda: actions.availability(monitor.current())[ActionName.SYNC_START],
        monitor,
        integrations.source_guard,
        ScheduleState(paths.schedule_state),
        action_log,
        history,
    )
    # Ab v0.6.1: Benachrichtigungen über den Wächter (Konzept 3.6, E31).
    notifier = Notifier(
        integrations.guard_channel, sync, notify_success=config.sync.schedule.notify_success
    )
    sync.attach_notifier(notifier)
    actions.attach_notifier(notifier)
    scheduler.attach_notifier(notifier)
    handler = CommandHandler(
        monitor,
        password_check,
        sync,
        mode,
        actions,
        integrations.source_guard,
        sync,
        scheduler,
        auto_shutdown,
        integrations.schedule_tour,
    )
    server = WorkerServer(runtime.socket_path(env), allowed_uid, handler)
    log_enabled_actions(actions, mode)
    scheduler.log_start()
    try:
        asyncio.run(
            _serve(
                server,
                password_check,
                monitor,
                actions,
                sync,
                (
                    *integrations.background,
                    sync.run,
                    scheduler.run,
                    auto_shutdown.run,
                    notifier.run,
                ),
                integrations.retry_status_now,
            )
        )
    except SocketPathError as exc:
        logger.error("%s", exc)
        return EXIT_STARTUP_ERROR
    return 0


def wake_on_lan(config: TwinRaidConfig, mode: RunMode) -> WolTarget | None:
    """Broadcast-Adresse für Wake-on-LAN (Konzept 4.2).

    Lässt sie sich nicht ableiten, startet der Worker nur dann nicht, wenn Wecken im
    Modus real freigeschaltet ist; sonst gibt es eine Warnung.
    """
    if mode is RunMode.MOCK:
        return None
    try:
        wol = resolve_wol_target(config.servers.target)
    except BroadcastError as exc:
        if config.actions.wake:
            raise
        logger.warning("Wake-on-LAN is not available: %s", exc)
        return None
    logger.info("Wake-on-LAN broadcast address: %s (%s)", wol.broadcast, wol.origin)
    return wol


def log_enabled_actions(actions: ActionCoordinator, mode: RunMode) -> None:
    if mode is not RunMode.REAL:
        return
    enabled = actions.enabled_groups()
    if not enabled:
        logger.info("Read-only real mode: status checks only, all actions are locked.")
        return
    names = ", ".join(group.value for group in enabled)
    logger.warning("Real mode: these actions are enabled in twinraid.yaml: %s", names)


def _touch(path: Path) -> None:
    path.touch(mode=0o600)
    os.utime(path)


async def heartbeat(path: Path, interval: float = HEARTBEAT_INTERVAL_SECONDS) -> None:
    """Aktualisiert regelmäßig eine Datei; der Docker-Healthcheck prüft ihr Alter."""
    while True:
        await asyncio.to_thread(_touch, path)
        await asyncio.sleep(interval)


async def _serve(
    server: WorkerServer,
    password_check: PasswordCheck,
    monitor: StatusMonitor,
    actions: ActionCoordinator,
    sync: SyncCoordinator,
    background: tuple[BackgroundTask, ...] = (),
    retry_status_now: Callable[[], None] = lambda: None,
) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)

    def reset_throttle() -> None:
        password_check.reset()
        logger.warning("Login throttling in the worker was reset (twinraid-admin unlock).")

    def retry_status() -> None:
        retry_status_now()
        logger.info("Retry of the status connection requested (twinraid-admin trust-host-key).")

    # SIGUSR1 kommt von "twinraid-admin unlock" über s6-svc -1.
    loop.add_signal_handler(signal.SIGUSR1, reset_throttle)
    # SIGUSR2 kommt von "twinraid-admin trust-host-key" über s6-svc -2 (Konzept 3.5, ab v0.4.4).
    loop.add_signal_handler(signal.SIGUSR2, retry_status)
    await server.start()
    tasks = [
        asyncio.create_task(heartbeat(server.path.parent / HEARTBEAT_FILE)),
        asyncio.create_task(monitor.run()),
        *(asyncio.create_task(task()) for task in background),
    ]
    logger.info("worker listening on %s", server.path)
    try:
        await stop.wait()
    finally:
        await sync.close()
        await actions.close()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await server.close()
        logger.info("worker stopped")
