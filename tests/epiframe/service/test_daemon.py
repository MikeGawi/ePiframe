import faulthandler
import json
import logging
import os
import signal
import socket
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, suppress
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from types import FrameType
from typing import Any
from unittest.mock import MagicMock, call, create_autospec, patch

import pytest
import requests

from epiframe.bot.telegram import CONNECTION_TIMEOUT, POLL_TIMEOUT, TelegramBot
from epiframe.buttons.watcher import FrameButtons
from epiframe.config import paths
from epiframe.core.logs import get_logger, setup_logging
from epiframe.core.releases import ReleaseCheck
from epiframe.display.controller import DisplayController
from epiframe.display.hdmi import HdmiPower
from epiframe.display.icons import Icon
from epiframe.display.process import ICON_TIMEOUT, STACK_WAIT, DisplayProcess
from epiframe.display.process import TIMEOUT as DISPLAY_TIMEOUT
from epiframe.mqtt.client import HomeAssistant
from epiframe.notify.conditions import Conditions
from epiframe.notify.message import State
from epiframe.notify.notifier import UNCLEAN_STOP, Kind, Notifier
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.photos.queue import State as QueueState
from epiframe.plugins.base import Plugin
from epiframe.plugins.problems import ProblemStore
from epiframe.service import daemon, unclean
from epiframe.service.daemon import (
    BOT_START,
    BUTTONS_START,
    INDEX_CHECK,
    INDEX_IDLE,
    INDEX_NICE,
    INDEX_RETRY,
    MQTT_START,
    NETWORK_URL,
    OFFLINE,
    ONLINE,
    PARTS,
    PREFETCH_CHECK,
    PREFETCH_IDLE,
    RELEASE_CHECK,
    STARTED,
    STOPPED,
    UPDATE_EXTRA,
    WEB_START,
    Parts,
    Service,
    handle_signals,
    run,
)
from epiframe.service.frame import Care, Frame, Trigger
from epiframe.service.health import Health
from epiframe.service.recovery import NetworkRecovery, RecoverySettings
from epiframe.service.refresh import Refresher
from epiframe.service.unclean import SERVICE_WARNING, SYSTEM_WARNING
from epiframe.service.watchdog import ALIVE, READY, STOPPING
from epiframe.stats.recorder import Recorder
from epiframe.temporary.model import Content
from epiframe.temporary.model import Kind as ContentKind
from epiframe.update.sources import BACKGROUND_INDEX_ENV
from epiframe.update.times import Step
from epiframe.version import VERSION
from tests.epiframe.service.conftest import WORKING, write_config

TOKEN = "1:abc"  # noqa: S105 (fake)
# FILE entries that exist on every machine (verification of a full config)
MACHINE_INDEPENDENT = {"convert_bin_path": __file__, "fbi_bin_path": __file__}

MakeService = Callable[..., Service]


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


@pytest.fixture
def refresher() -> MagicMock:
    mock: MagicMock = create_autospec(Refresher, instance=True)
    mock.problem = "broken"  # instance attributes: not in the spec
    mock.times = {}
    return mock


def indexer() -> MagicMock:
    mock: MagicMock = create_autospec(Refresher, instance=True)
    mock.run.return_value = 0
    mock.problem = "broken"
    return mock


@pytest.fixture
def display() -> MagicMock:
    mock: MagicMock = create_autospec(DisplayController, instance=True)
    return mock


@pytest.fixture
def make_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    plugins: MagicMock,
    refresher: MagicMock,
    display: MagicMock,
) -> Iterator[MakeService]:
    monkeypatch.chdir(tmp_path)  # relative paths of the default config
    for name in ("NOTIFY_SOCKET", "WATCHDOG_USEC", "WATCHDOG_PID"):
        monkeypatch.delenv(name, raising=False)  # tests under systemd
    monkeypatch.setattr(paths, "USERS_DB_FILE", str(tmp_path / "users.db"))
    monkeypatch.setattr(paths, "SECRET_KEY_FILE", str(tmp_path / "secret.key"))
    plugins.return_value.with_hook.return_value = []
    services: list[Service] = []

    def make(parts: Parts = PARTS[None], **entries: str) -> Service:
        config = tmp_path / "config.cfg"
        write_config(config, **(WORKING | MACHINE_INDEPENDENT | entries))
        factory = partial(
            Frame,
            root=paths.EPIFRAME_DIR,
            plugins_dir=tmp_path / "plugins",
            hdmi=create_autospec(HdmiPower, instance=True),
        )
        service = Service(
            parts,
            config,
            refresher=refresher,
            display=display,
            frame_factory=factory,
        )
        service.indexer = indexer()  # never a real background process in tests
        service.prefetcher = indexer()
        service.releases = create_autospec(ReleaseCheck, instance=True)  # no GitHub
        services.append(service)
        return service

    yield make
    for service in services:  # no threads left behind by a failed test
        service.stop()
        service.scheduler.stop()


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def listening(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def wait_until(condition: Callable[[], object], timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records]


# ------------------------------------------------------------------ the parts


def test_parts() -> None:
    assert PARTS[None] == Parts(
        schedule=True, web=True, telegram=True, home_assistant=True, buttons=True
    )
    assert PARTS["web"] == Parts(
        schedule=False, web=True, telegram=False, home_assistant=False, buttons=False
    )
    assert PARTS["telegram"] == Parts(
        schedule=False, web=False, telegram=True, home_assistant=False, buttons=False
    )


def test_init(make_service: MakeService, tmp_path: Path) -> None:
    service = make_service(PARTS["web"])

    assert service.frame.config_file == tmp_path / "config.cfg"
    assert service.scheduler.frame is service.frame
    assert service.scheduler.scheduled is False


def test_default_config_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(paths, "CONFIG_FILE", str(tmp_path / "config.cfg"))
    frames: list[tuple[Any, ...]] = []

    def factory(*arguments: Any) -> MagicMock:
        frames.append(arguments)
        return MagicMock()

    service = Service(frame_factory=factory)

    assert frames == [(service.trigger, str(tmp_path / "config.cfg"))]
    assert isinstance(service.refresher, Refresher)
    # every display change runs in its own process (the GPIO lines are freed)
    assert isinstance(service.display, DisplayProcess)
    assert service.display.settings() is service.frame.config
    assert service.scheduler.start_refresh == service.start_update


def test_frame_triggers_go_to_the_scheduler(make_service: MakeService) -> None:
    service = make_service()

    service.frame.redisplay()

    assert service.scheduler.wait(0) == (False, Trigger.REDISPLAY)


# -------------------------------------------------------------- photo change


def test_start_update(
    make_service: MakeService, refresher: MagicMock, display: MagicMock, tmp_path: Path
) -> None:
    service = make_service(slide_interval="600")
    refresher.run.return_value = 0
    (tmp_path / "photo.bmp").write_bytes(b"BM")

    assert service.start_update(("prepare", "--again")) is True

    # a hanging update is stopped after the slide interval
    refresher.run.assert_called_once_with(("prepare", "--again"), 600)
    display.change_icons.assert_called_once_with((Icon.BUSY,), ())
    display.show.assert_called_once_with(Path("photo.bmp"), overlays=False)


def test_overlays_without_the_busy_icon(
    make_service: MakeService, refresher: MagicMock, display: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    refresher.run.return_value = 0
    (tmp_path / "photo.bmp").write_bytes(b"BM")

    assert service.start_update(list(Trigger.OVERLAYS.arguments)) is True

    display.change_icons.assert_not_called()  # it takes a second
    # a small change of the overlays may get a partial refresh
    display.show.assert_called_once_with(Path("photo.bmp"), overlays=True)


def test_temporary_content_is_shown(
    make_service: MakeService, refresher: MagicMock, display: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    refresher.run.return_value = 0
    (tmp_path / "photo.bmp").write_bytes(b"BM")
    (tmp_path / "temporary_photo.bmp").write_bytes(b"BM")

    assert service.start_update(list(Trigger.TEMPORARY.arguments)) is True

    display.change_icons.assert_called_once_with((Icon.BUSY,), ())
    display.show.assert_called_once_with(Path("temporary_photo.bmp"), overlays=False)
    assert not service.photo_times  # not a photo change


def test_temporary_content_without_its_picture(
    make_service: MakeService, refresher: MagicMock, display: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    refresher.run.return_value = 0
    (tmp_path / "photo.bmp").write_bytes(b"BM")

    assert service.start_update(list(Trigger.TEMPORARY.arguments)) is False

    display.show.assert_not_called()


def test_temporary_content_shown_again(
    make_service: MakeService, display: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    (tmp_path / "photo.bmp").write_bytes(b"BM")
    (tmp_path / "temporary_photo.bmp").write_bytes(b"BM")
    until = datetime.now().astimezone() + timedelta(hours=1)
    service.frame.temporary_file.save(Content(ContentKind.MESSAGE, until, "Dinner"))

    service.take_care(Care.SHOW)

    display.show.assert_called_once_with(Path("temporary_photo.bmp"))


def test_clean_the_display(
    make_service: MakeService, display: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    (tmp_path / "photo.bmp").write_bytes(b"BM")
    display.clean.side_effect = lambda path: busy.append(service.frame.busy)
    busy: list[bool] = []

    assert service.take_care(Care.CLEAN) is False

    display.clean.assert_called_once_with(Path("photo.bmp"))
    assert busy == [True]
    assert service.frame.busy is False
    assert service.update_deadline is None


@pytest.mark.parametrize("photo", [True, False])
def test_show_the_photo_again(
    make_service: MakeService, display: MagicMock, tmp_path: Path, photo: bool
) -> None:
    service = make_service()
    if photo:
        (tmp_path / "photo.bmp").write_bytes(b"BM")

    assert service.take_care(Care.SHOW) is False

    shown = [call(Path("photo.bmp"))] if photo else []
    assert display.show.call_args_list == shown


def test_storage_powers_off_after_the_clearing(
    make_service: MakeService, display: MagicMock
) -> None:
    service = make_service()
    steps = MagicMock()
    service.frame.power_off = steps.power_off  # type: ignore[method-assign]
    display.clear.side_effect = steps.clear

    assert service.take_care(Care.STORAGE) is True

    assert [call[0] for call in steps.method_calls] == ["clear", "power_off"]


def test_storage_stays_on_when_the_clearing_fails(
    make_service: MakeService, display: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    service = make_service()
    service.frame.power_off = MagicMock()  # type: ignore[method-assign]
    display.clear.side_effect = OSError("SPI")

    assert service.take_care(Care.STORAGE) is False

    service.frame.power_off.assert_not_called()
    display.change_icons.assert_called_once_with((Icon.ERROR,), (Icon.BUSY,))
    assert "Error cleaning the display: SPI" in messages(caplog)


def test_cleaning_and_overlays_only_with_the_schedule(
    make_service: MakeService,
) -> None:
    service = make_service(PARTS["telegram"])

    service.start()
    service.shutdown()

    assert "cleaning" not in [thread.name for thread in service.threads]
    assert "overlays" not in [thread.name for thread in service.threads]


def test_photo_change_times_go_to_the_next_sample(
    make_service: MakeService,
    refresher: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = make_service(use_web="1", show_stats="1")
    refresher.run.return_value = 0
    refresher.times = {Step.GETTING: 2.1, Step.CONVERSION: 7.3}
    (tmp_path / "photo.bmp").write_bytes(b"BM")
    samples: list[dict[str, float]] = []
    recorder = create_autospec(Recorder, instance=True)
    recorder.record.side_effect = samples.append

    service.start_update(("prepare",))
    service._sample(recorder)
    service._sample(recorder)

    first, second = samples
    assert list(first) == [
        "photo_getting",
        "photo_conversion",
        "photo_display",
        "photo_total",
    ]
    assert first["photo_conversion"] == 7.3
    assert first["photo_total"] >= first["photo_display"] >= 0
    assert second == {}


def test_no_times_of_a_calibration_pattern_or_a_failed_change(
    make_service: MakeService, refresher: MagicMock, display: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    refresher.run.return_value = 0
    (tmp_path / "photo.bmp").write_bytes(b"BM")

    service.start_update(("prepare", "--calibrate"))  # it logs no times
    refresher.times = {Step.CONVERSION: 7.3}
    display.show.side_effect = OSError("SPI")
    service.start_update(("prepare",))

    assert not service.photo_times


def test_busy_until_the_display_shows_the_photo(
    make_service: MakeService,
    refresher: MagicMock,
    display: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = make_service()
    refresher.run.return_value = 0
    (tmp_path / "photo.bmp").write_bytes(b"BM")
    seen: list[tuple[str, bool]] = []
    published: list[bool] = []
    monkeypatch.setattr(
        daemon, "publish", lambda when, busy=False, held=False: published.append(busy)
    )

    def run(*args: object) -> int:
        seen.append(("run", service.frame.busy))
        return 0

    refresher.run.side_effect = run
    display.show.side_effect = lambda path, **_: seen.append(
        ("show", service.frame.busy)
    )

    service.start_update(("prepare",))

    assert seen == [("run", True), ("show", True)]
    assert service.frame.busy is False
    assert published == [True, False]


def test_not_busy_after_a_failed_update(
    make_service: MakeService,
    refresher: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = make_service()
    published: list[bool] = []
    monkeypatch.setattr(
        daemon, "publish", lambda when, busy=False, held=False: published.append(busy)
    )
    refresher.run.side_effect = OSError("can't start")

    with pytest.raises(OSError, match="can't start"):
        service.start_update(("prepare",))

    assert service.frame.busy is False
    assert published == [True, False]


def test_prepared_photo_is_shown(
    make_service: MakeService, display: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    (tmp_path / "photo.bmp").write_bytes(b"BM")

    service.updated(0)

    display.show.assert_called_once_with(Path("photo.bmp"), overlays=False)


def test_failed_update_shows_nothing(
    make_service: MakeService, display: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    (tmp_path / "photo.bmp").write_bytes(b"BM")  # the previous photo

    assert service.updated(1) is False
    assert service.updated(None) is False  # not started

    display.show.assert_not_called()
    # the busy icon becomes the error icon
    assert display.change_icons.call_args_list == [
        call((Icon.ERROR,), (Icon.BUSY,)),
        call((Icon.ERROR,), (Icon.BUSY,)),
    ]


def test_no_prepared_photo(
    make_service: MakeService, display: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    assert make_service().updated(0) is False

    display.show.assert_not_called()
    display.change_icons.assert_called_once_with((Icon.ERROR,), (Icon.BUSY,))
    assert messages(caplog) == ["Error sending photo to display: no converted photo!"]


def test_display_error_doesnt_end_the_service(
    make_service: MakeService,
    display: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = make_service()
    (tmp_path / "photo.bmp").write_bytes(b"BM")
    display.show.side_effect = OSError("GPIO busy")
    display.change_icons.side_effect = OSError("GPIO still busy")

    service.updated(0)

    display.change_icons.assert_called_once_with((Icon.ERROR,), (Icon.BUSY,))
    assert messages(caplog) == [
        "Error sending photo to display: GPIO busy",
        "Error showing the status icons: GPIO still busy",
    ]


# ------------------------------------------------------------------- network


@pytest.fixture
def connection(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """Results of the next internet checks (``None``: connected)."""
    results: list[str | None] = []

    def check(url: str, timeout: float) -> str | None:
        assert url == NETWORK_URL
        return results.pop(0)

    monkeypatch.setattr(daemon, "check_internet", check)
    return results


def test_offline_icon_follows_the_connection(
    make_service: MakeService,
    display: MagicMock,
    connection: list[str | None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = make_service(offline_icon="1")
    connection.extend([None, None, "timed out", "timed out", None])

    for _ in range(5):
        service.check_network()

    # only the changes (the first check: the icon state is unknown)
    assert display.change_icons.call_args_list == [
        call((), (Icon.OFFLINE,)),
        call((Icon.OFFLINE,), ()),
        call((), (Icon.OFFLINE,)),
    ]
    # no "back" on the first check
    assert messages(caplog) == [f"{OFFLINE} timed out", ONLINE]


def test_check_without_the_offline_icon(
    make_service: MakeService,
    display: MagicMock,
    connection: list[str | None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = make_service(offline_icon="0")
    connection.extend(["timed out", None])

    service.check_network()
    service.check_network()

    assert online(service) is True
    assert messages(caplog) == [f"{OFFLINE} timed out", ONLINE]
    display.change_icons.assert_not_called()


def test_offline_icon_shown_once_enabled(
    make_service: MakeService,
    display: MagicMock,
    connection: list[str | None],
    tmp_path: Path,
) -> None:
    service = make_service(offline_icon="0")
    connection.extend(["timed out", "timed out"])
    service.check_network()
    service.frame.config.set("offline_icon", "1")

    service.check_network()

    display.change_icons.assert_called_once_with((Icon.OFFLINE,), ())


@pytest.mark.parametrize(
    ("entries", "settings"),
    [
        ({}, RecoverySettings()),
        (
            {
                "network_recovery": "0",
                "network_recovery_after": "5",
                "network_reboot": "1",
            },
            RecoverySettings(enabled=False, minutes=5, reboot=True),
        ),
    ],
)
def test_network_check_drives_the_recovery(
    make_service: MakeService,
    connection: list[str | None],
    entries: dict[str, str],
    settings: RecoverySettings,
) -> None:
    service = make_service(**entries)
    recovery = MagicMock(spec=NetworkRecovery)
    service.recovery = recovery
    connection.extend(["timed out", None])

    service.check_network()
    service.check_network()

    assert recovery.check.call_args_list == [
        call(False, settings),
        call(True, settings),
    ]


def test_recovery_pauses_until_the_stop(make_service: MakeService) -> None:
    service = make_service()
    service.stop()

    assert service.recovery.pause(100) is True  # the stop event's wait


def online(service: Service) -> bool | None:
    return service.online


@pytest.mark.parametrize(("enabled", "runs"), [("1", 1), ("0", 0)])
def test_release_check(
    make_service: MakeService,
    monkeypatch: pytest.MonkeyPatch,
    enabled: str,
    runs: int,
) -> None:
    service = make_service(check_new_version=enabled)
    waits: list[float] = []

    def wait(seconds: float) -> bool:
        waits.append(seconds)
        service.stop()
        return True

    monkeypatch.setattr(service.stopping, "wait", wait)
    service.watch_releases()

    assert service.releases.run.call_count == runs  # type: ignore[attr-defined]
    assert waits == [RELEASE_CHECK]


def test_release_check_error_is_logged(
    make_service: MakeService, caplog: pytest.LogCaptureFixture
) -> None:
    service = make_service()

    def broken() -> None:
        service.stop()
        raise OSError("disk full")

    service.releases.run.side_effect = broken  # type: ignore[attr-defined]
    service.watch_releases()

    assert messages(caplog) == ["Error checking for a new ePiframe version! disk full"]


def test_network_check_error_is_logged(
    make_service: MakeService,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = make_service()

    def broken() -> None:
        service.stop()
        raise ValueError("broken config")

    monkeypatch.setattr(service, "check_network", broken)
    service.watch_network()

    assert messages(caplog) == ["Error checking the internet connection! broken config"]


# --------------------------------------------------------- background indexing


def test_indexing_when_a_full_scan_is_due(
    make_service: MakeService, caplog: pytest.LogCaptureFixture
) -> None:
    service = make_service()  # a new index: the local full scan is due

    wait = service.index_photos()

    assert wait == INDEX_CHECK
    service.indexer.run.assert_called_once_with(  # type: ignore[attr-defined]
        ["index"], idle=INDEX_IDLE, nice=INDEX_NICE
    )
    assert "Background photo indexing of: Local" in messages(caplog)


def test_no_indexing_when_nothing_is_due(make_service: MakeService) -> None:
    service = make_service(use_local="0")

    assert service.index_photos() == INDEX_CHECK
    service.indexer.run.assert_not_called()  # type: ignore[attr-defined]


def test_failed_indexing_is_retried_later(make_service: MakeService) -> None:
    service = make_service()
    service.indexer.run.return_value = 1  # type: ignore[attr-defined]

    assert service.index_photos() == INDEX_RETRY


def test_indexing_loop_logs_errors(
    make_service: MakeService,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = make_service()
    waits: list[float | None] = []

    def broken() -> float:
        raise ValueError("broken index")

    def wait(seconds: float | None = None) -> bool:
        waits.append(seconds)
        service.stop()
        return True

    monkeypatch.setattr(service, "index_photos", broken)
    monkeypatch.setattr(service.stopping, "wait", wait)
    service.run_indexing()

    assert waits == [INDEX_RETRY]
    assert messages(caplog) == ["Error checking the photo index! broken index"]


def test_photo_changes_leave_full_scans_to_the_indexing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    write_config(tmp_path / "config.cfg", **(WORKING | MACHINE_INDEPENDENT))
    service = Service(PARTS["web"], tmp_path / "config.cfg")

    assert service.refresher.environment == {BACKGROUND_INDEX_ENV: "1"}
    assert service.indexer.environment == {}


# --------------------------------------------------------------- run and stop


def test_run_serves_the_webui_until_stopped(
    make_service: MakeService,
    refresher: MagicMock,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    port = free_port()
    service = make_service(web_host="127.0.0.1", web_port=str(port), use_web="1")
    runner = threading.Thread(target=service.run)
    runner.start()
    try:
        # WEB_START is logged before the server binds its socket: wait for the port
        wait_until(lambda: listening(port))
        answer = requests.get(f"http://127.0.0.1:{port}/api/action=next", timeout=10)
        wait_until(lambda: refresher.run.called)
    finally:
        service.stop()
        runner.join(timeout=30)

    assert not runner.is_alive()
    assert answer.json() == {"status": "OK"}
    refresher.run.assert_any_call(("prepare",), service.frame.slide_interval)
    refresher.stop.assert_called_once_with()  # at the stop
    assert messages(caplog)[0] == STARTED
    assert WEB_START in messages(caplog)
    assert messages(caplog)[-1] == STOPPED
    assert [thread.name for thread in service.threads] == [
        "scheduler",
        "indexer",
        "prefetch",
        "stats",
        "web",
        "telegram",
        "mqtt",
        "buttons",
        "cleaning",
        "overlays",
        "network",
        "releases",
    ]
    assert not any(thread.is_alive() for thread in service.threads)
    # the first statistics sample is written when the service stops
    with closing(sqlite3.connect(tmp_path / "stats.db")) as connection:
        assert connection.execute("SELECT COUNT(*) FROM metrics").fetchone()[0] > 0


def test_only_the_bot(make_service: MakeService) -> None:
    service = make_service(PARTS["telegram"])

    service.start()
    service.shutdown()

    assert [thread.name for thread in service.threads] == [
        "scheduler",
        "indexer",  # the bot triggers photo changes too
        "prefetch",
        "telegram",
        "network",
        "releases",
    ]


def marker_exists() -> bool:
    return Path(paths.SERVICE_MARKER_FILE).exists()


def test_clean_stop_of_the_whole_service(
    make_service: MakeService, caplog: pytest.LogCaptureFixture
) -> None:
    service = make_service()

    service.start()
    assert marker_exists()
    service.shutdown()

    assert not marker_exists()
    assert SYSTEM_WARNING not in messages(caplog)
    assert SERVICE_WARNING not in messages(caplog)


def test_parts_leave_the_marker_alone(make_service: MakeService) -> None:
    unclean.started(boot="other")  # the whole service runs
    service = make_service(PARTS["web"])

    service.start()
    service.shutdown()

    assert marker_exists()
    assert unclean.last_unclean() is None


def test_unclean_stop_checks_the_databases(
    make_service: MakeService, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    unclean.started(boot="before the power cut")
    service = make_service()
    photos = Path(service.frame.config.get("photo_db_file")).absolute()
    photos.write_bytes(b"garbage" * 1000)
    stats = service.frame.stats_file.absolute()
    stats.write_bytes(b"garbage" * 1000)

    service.check_last_stop()

    assert SYSTEM_WARNING in messages(caplog)
    assert not photos.exists()
    assert not stats.exists()
    assert len(list(tmp_path.glob("*.broken-*"))) == 2
    assert unclean.last_unclean() is not None


def test_stop_checks_never_stop_the_service(
    make_service: MakeService,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr(unclean, "started", fail)
    monkeypatch.setattr(unclean, "stopped", fail)
    service = make_service()

    service.start()
    service.shutdown()

    assert (
        messages(caplog).count(
            "Error checking the stops of the service! read-only file system"
        )
        == 2
    )


def test_webui_start_is_retried(
    make_service: MakeService,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[float] = []
    monkeypatch.setattr(daemon, "RETRY", 0.01)
    service = make_service(PARTS["web"], use_web="1")

    def fail() -> None:
        attempts.append(time.monotonic())
        raise OSError("Address already in use")

    monkeypatch.setattr(service, "serve_web", fail)
    service.start()
    wait_until(lambda: len(attempts) >= 2)
    service.shutdown()

    assert "Error configuring WebUI! Address already in use" in caplog.text


def test_run_serves_https(
    make_service: MakeService, refresher: MagicMock, tmp_path: Path
) -> None:
    plain, secure = free_port(), free_port()
    service = make_service(
        web_host="127.0.0.1",
        web_port=str(plain),
        use_web="1",
        web_https="1",
        web_https_port=str(secure),
    )
    runner = threading.Thread(target=service.run)
    runner.start()
    try:
        wait_until(lambda: listening(plain) and listening(secure))
        redirect = requests.get(
            f"http://127.0.0.1:{plain}/api/get_status",
            allow_redirects=False,
            timeout=10,
        )
        answer = requests.get(
            f"https://127.0.0.1:{secure}/api/get_status",
            verify=paths.WEB_CERTIFICATE_FILE,
            timeout=10,
        )
    finally:
        service.stop()
        runner.join(timeout=30)

    assert not runner.is_alive()
    assert redirect.status_code == 307
    assert redirect.headers["Location"] == f"https://127.0.0.1:{secure}/api/get_status"
    assert answer.status_code == 200


def test_webui_disabled(
    make_service: MakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = make_service(use_web="0")
    monkeypatch.setattr(daemon, "WebUI", MagicMock(side_effect=AssertionError))

    service.serve_web()  # returns at once


def test_bot(
    make_service: MakeService,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bot = create_autospec(TelegramBot)
    monkeypatch.setattr(daemon, "TelegramBot", bot)
    service = make_service(PARTS["telegram"], use_telebot="1", token=TOKEN)

    service.start()
    wait_until(lambda: bot.return_value.start.called)
    service.shutdown()

    bot.assert_called_once_with(service.frame)
    bot.return_value.stop.assert_called_once_with()
    assert BOT_START in messages(caplog)


def test_home_assistant(
    make_service: MakeService,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = create_autospec(HomeAssistant)
    monkeypatch.setattr("epiframe.mqtt.client.HomeAssistant", client)
    service = make_service(use_mqtt="1", mqtt_host="broker")

    service.serve_mqtt()

    client.assert_called_once_with(
        service.frame, service.stopping, health=service.frame_health
    )
    client.return_value.run.assert_called_once_with()
    assert MQTT_START in messages(caplog)


def test_frame_health(make_service: MakeService) -> None:
    service = make_service()
    assert service.frame_health() == Health(None, {})

    service.online = False
    service.notifier.problem(Kind.PHOTO, "No photos")

    assert service.frame_health() == Health(False, {Kind.PHOTO.problem: "No photos"})


def test_home_assistant_disabled(
    make_service: MakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = create_autospec(HomeAssistant)
    monkeypatch.setattr("epiframe.mqtt.client.HomeAssistant", client)

    make_service().serve_mqtt()  # returns at once

    client.assert_not_called()


def test_buttons(
    make_service: MakeService,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    buttons = create_autospec(FrameButtons)
    monkeypatch.setattr("epiframe.buttons.watcher.FrameButtons", buttons)
    service = make_service(use_buttons="1")

    service.run_buttons()

    buttons.assert_called_once_with(service.frame, service.stopping)
    buttons.return_value.run.assert_called_once_with()
    assert BUTTONS_START in messages(caplog)


def test_buttons_disabled(
    make_service: MakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    buttons = create_autospec(FrameButtons)
    monkeypatch.setattr("epiframe.buttons.watcher.FrameButtons", buttons)

    make_service().run_buttons()  # returns at once

    buttons.assert_not_called()


def test_bot_not_started_after_the_stop(
    make_service: MakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    bot = create_autospec(TelegramBot)
    monkeypatch.setattr(daemon, "TelegramBot", bot)
    service = make_service(use_telebot="1", token=TOKEN)
    service.stop()

    service.run_bot()

    bot.return_value.start.assert_not_called()


def test_bot_disabled(
    make_service: MakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = make_service(use_telebot="0")
    monkeypatch.setattr(daemon, "TelegramBot", MagicMock(side_effect=AssertionError))

    service.run_bot()


def test_no_stats_when_disabled(make_service: MakeService, tmp_path: Path) -> None:
    service = make_service(use_web="1", show_stats="0")
    service.stop()

    service.record_stats()

    assert not (tmp_path / "stats.db").exists()


def test_stats_errors_are_logged(
    make_service: MakeService,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = make_service(use_web="1", show_stats="1")
    monkeypatch.setattr(
        service.frame, "refresh", MagicMock(side_effect=OSError("disk"))
    )
    monkeypatch.setattr(service.stopping, "wait", lambda timeout: service.stop())

    service.record_stats()

    assert "Error getting statistics! disk" in caplog.text


def plugin(body: Callable[[Frame, threading.Event], object]) -> MagicMock:
    mock: MagicMock = create_autospec(Plugin, instance=True)
    mock.name = "Clock"
    mock.folder = "clock"
    mock.service_thread.side_effect = body
    return mock


def test_plugin_threads(
    make_service: MakeService, plugins: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    seen: list[Frame] = []

    def wait_for_stop(frame: Frame, stop: threading.Event) -> None:
        seen.append(frame)
        stop.wait()

    def broken(frame: Frame, stop: threading.Event) -> None:
        raise RuntimeError("no clock")

    plugins.return_value.with_hook.return_value = [
        plugin(wait_for_stop),
        plugin(broken),
    ]
    service = make_service(PARTS["web"])

    service.start()
    wait_until(lambda: "no clock" in caplog.text)
    service.shutdown()

    plugins.return_value.with_hook.assert_called_with("service_thread")
    assert seen == [service.frame]
    assert "Service thread of plugin Clock failed: RuntimeError('no clock')" in (
        caplog.text
    )
    assert ProblemStore().problems()["clock"].problem == (
        "Its service thread failed: RuntimeError('no clock')"
    )
    assert [thread.name for thread in service.threads][-2:] == [
        "plugin clock",
        "plugin clock",
    ]
    assert not any(thread.is_alive() for thread in service.threads)


def test_stuck_thread_is_reported(
    make_service: MakeService,
    plugins: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    release = threading.Event()
    plugins.return_value.with_hook.return_value = [
        plugin(lambda frame, stop: release.wait())
    ]
    monkeypatch.setattr(daemon, "STOP_TIMEOUT", 0)
    service = make_service(PARTS["telegram"])

    service.start()
    service.shutdown()
    release.set()

    warning = caplog.records[-2].getMessage()
    assert warning.startswith("Threads still running when stopping: ")
    assert warning.endswith("plugin clock")


def test_bot_stops_within_the_stop_timeout() -> None:
    # the bot stops after its running getUpdates request: the library waits
    # for its answer POLL_TIMEOUT seconds (+ CONNECTION_TIMEOUT for a slow one)
    assert POLL_TIMEOUT + CONNECTION_TIMEOUT <= daemon.STOP_TIMEOUT


# ---------------------------------------------------------------- watchdog


def test_systemd_notifications_and_watchdog(
    make_service: MakeService, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    service = make_service(PARTS["telegram"])
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind(str(tmp_path / "notify"))
        server.settimeout(5)
        monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "notify"))
        monkeypatch.setenv("WATCHDOG_USEC", "20000")  # every 10 ms
        monkeypatch.setenv("WATCHDOG_PID", str(os.getpid()))

        service.start()
        received = [server.recv(100).decode() for _ in range(3)]
        service.shutdown()
        while (message := server.recv(100).decode()) == ALIVE:
            pass

    assert received == [READY, ALIVE, ALIVE]
    assert message == STOPPING
    assert service.threads[-1].name == "watchdog"
    assert not service.threads[-1].is_alive()


def test_no_watchdog_thread_without_systemd(make_service: MakeService) -> None:
    service = make_service(PARTS["telegram"])

    service.start()
    service.shutdown()

    assert "watchdog" not in [thread.name for thread in service.threads]


def thread(name: str, *, alive: bool) -> threading.Thread:
    mock: MagicMock = create_autospec(threading.Thread, instance=True)
    mock.name = name
    mock.is_alive.return_value = alive
    return mock


def test_health_of_the_threads(make_service: MakeService) -> None:
    service = make_service()
    service.threads = [
        thread("scheduler", alive=True),
        thread("plugin clock", alive=False),  # plugin threads may end
    ]

    assert service.health() is None
    service.threads.append(thread("web", alive=False))
    assert service.health() == "the web thread stopped"
    service.stop()
    assert service.health() is None  # stopping: the threads end


def test_health_of_the_photo_change(make_service: MakeService) -> None:
    service = make_service()
    service.update_deadline = 100.0

    assert service.health(now=100.0) is None
    assert service.health(now=100.5) == "a photo change runs past its time limit"


@pytest.mark.parametrize("code", [0, RuntimeError("broken")])
def test_photo_change_deadline(
    make_service: MakeService, refresher: MagicMock, code: int | Exception
) -> None:
    service = make_service()
    deadlines: list[float | None] = []

    def run(arguments: object, timeout: float) -> int:
        deadlines.append(service.update_deadline)
        if isinstance(code, Exception):
            raise code
        return code

    refresher.run.side_effect = run
    before = time.monotonic()
    with suppress(RuntimeError):
        service.start_update(("prepare",))

    (deadline,) = deadlines
    assert deadline is not None
    expected = before + service.frame.slide_interval + UPDATE_EXTRA
    assert expected <= deadline <= expected + 5
    assert service.update_deadline is None


def test_update_extra_covers_the_display_processes() -> None:
    # busy and error icons, the photo with its second attempt
    assert UPDATE_EXTRA > 2 * ICON_TIMEOUT + 2 * (DISPLAY_TIMEOUT + STACK_WAIT)


# --------------------------------------------------------------------- command


def test_handle_signals(monkeypatch: pytest.MonkeyPatch) -> None:
    handlers: dict[int, Callable[[int, FrameType | None], None]] = {}
    monkeypatch.setattr(
        signal, "signal", lambda number, handler: handlers.update({number: handler})
    )
    service = MagicMock()

    handle_signals(service)
    handlers[signal.SIGTERM](signal.SIGTERM, None)

    assert set(handlers) == {signal.SIGTERM, signal.SIGINT}
    service.stop.assert_called_once_with()


@pytest.fixture
def clean_logger() -> Iterator[None]:
    yield
    setup_logging(console=False)
    get_logger().setLevel(logging.NOTSET)


@pytest.mark.usefixtures("clean_logger")
def test_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    service = MagicMock()
    service.frame.config.get.return_value = str(tmp_path / "logs" / "service.log")
    created: list[Parts] = []

    def make(parts: Parts) -> MagicMock:
        created.append(parts)
        return service

    monkeypatch.setattr(daemon, "Service", make)
    monkeypatch.setattr(daemon, "handle_signals", lambda served: served.handled())
    enabled: list[dict[str, object]] = []
    monkeypatch.setattr(
        faulthandler, "enable", lambda **options: enabled.append(options)
    )

    assert run("telegram") == 0

    assert created == [PARTS["telegram"]]
    service.frame.config.get.assert_called_with("log_files")
    service.handled.assert_called_once_with()
    service.run.assert_called_once_with()
    assert enabled == [{"all_threads": True}]
    get_logger("service").info("To the file")
    assert "To the file" in (tmp_path / "logs" / "service.log").read_text()


@pytest.mark.usefixtures("clean_logger")
def test_run_with_a_broken_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config.cfg"
    config.write_text("not an ini file")
    monkeypatch.setattr(paths, "CONFIG_FILE", str(config))

    assert run() == 1

    assert f"Error loading {config} configuration file!" in capsys.readouterr().out


# --------------------------------------------------------------- notifications


def spy(service: Service) -> MagicMock:
    """Replace the notifier of ``service`` with a recording double."""
    notifier: MagicMock = create_autospec(Notifier, instance=True)
    service.notifier = notifier
    return notifier


def test_notifier_of_the_frame(make_service: MakeService) -> None:
    service = make_service()

    assert service.notifier.frame is service.frame


def test_shown_photo_resolves_the_photo_problem(
    make_service: MakeService, refresher: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    notifier = spy(service)
    refresher.run.return_value = 0
    (tmp_path / "photo.bmp").write_bytes(b"BM")

    service.start_update(("prepare",))

    notifier.resolved.assert_called_once_with(Kind.PHOTO)
    notifier.problem.assert_not_called()


def test_failed_photo_changes_are_reported(
    make_service: MakeService, display: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    notifier = spy(service)

    service.updated(1)  # the refresher's problem: "broken"
    service.updated(0)  # no converted photo
    (tmp_path / "photo.bmp").write_bytes(b"BM")
    display.show.side_effect = OSError("GPIO busy")
    service.updated(0)

    assert notifier.problem.call_args_list == [
        call(Kind.PHOTO, "broken"),
        call(Kind.PHOTO, "no converted photo"),
        call(Kind.PHOTO, "the display: GPIO busy"),
    ]
    notifier.resolved.assert_not_called()


def test_indexing_is_reported(make_service: MakeService) -> None:
    service = make_service()
    notifier = spy(service)
    service.indexer.run.return_value = 1  # type: ignore[attr-defined]

    service.index_photos()
    service.indexer.run.return_value = 0  # type: ignore[attr-defined]
    service.index_photos()

    notifier.problem.assert_called_once_with(Kind.INDEX, "broken")
    notifier.resolved.assert_called_once_with(Kind.INDEX)


def test_indexing_error_is_reported(
    make_service: MakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = make_service()
    notifier = spy(service)

    def broken() -> float:
        service.stop()
        raise ValueError("broken index")

    monkeypatch.setattr(service, "index_photos", broken)
    service.run_indexing()

    notifier.problem.assert_called_once_with(Kind.INDEX, "broken index")


def test_unclean_stop_is_reported(make_service: MakeService) -> None:
    unclean.started(boot="before the power cut")
    service = make_service()
    notifier = spy(service)

    service.check_last_stop()

    notifier.event.assert_called_once_with("unclean_stop", UNCLEAN_STOP, State.PROBLEM)


def test_failed_update_is_reported(
    make_service: MakeService, caplog: pytest.LogCaptureFixture
) -> None:
    Path(paths.FAILED_UPDATE_FILE).write_text(
        '{"failed": "v2.6.0", "version": "v2.5.0", "log": "/var/x.log"}'
    )
    service = make_service()
    notifier = spy(service)

    service.check_last_stop()

    notifier.event.assert_called_once_with(
        "update_failed",
        "the update to ePiframe v2.6.0 failed, v2.5.0 runs again with the settings"
        " of before the update (log: /var/x.log)",
        State.PROBLEM,
        detail="v2.6.0",
    )
    assert "Warning! The update to ePiframe v2.6.0 failed" in caplog.text
    assert not Path(paths.FAILED_UPDATE_FILE).exists()  # told once


def write_update_mark(version: str) -> None:
    Path(paths.UPDATE_STARTED_FILE).write_text(
        json.dumps({"version": version, "tag": "v9.0.0", "time": 1.0})
    )


def test_update_result_is_reported(make_service: MakeService) -> None:
    write_update_mark("v1.0.0")
    service = make_service()
    notifier = spy(service)

    with patch("epiframe.core.updater.running", return_value=False):
        service.check_update()
        service.check_update()  # told once

    notifier.event.assert_called_once_with(
        "updated", f"ePiframe was updated from v1.0.0 to {VERSION}", detail=VERSION
    )


@pytest.mark.parametrize("went_back", [False, True])
def test_update_without_a_new_version(
    make_service: MakeService, went_back: bool
) -> None:
    write_update_mark(VERSION)
    service = make_service()
    service.update_went_back = went_back
    notifier = spy(service)

    with patch("epiframe.core.updater.running", return_value=False):
        service.check_update()

    assert notifier.event.called is not went_back  # a failure was told at the start
    assert not Path(paths.UPDATE_STARTED_FILE).exists()


def test_failed_update_is_not_told_twice(make_service: MakeService) -> None:
    Path(paths.FAILED_UPDATE_FILE).write_text(
        '{"failed": "v9.0.0", "version": "v2.5.0", "log": "/var/x.log"}'
    )
    service = make_service()
    spy(service)

    service.check_last_stop()

    assert service.update_went_back


def test_clean_stop_is_not_reported(make_service: MakeService) -> None:
    service = make_service()
    notifier = spy(service)

    service.check_last_stop()  # the first start: no marker yet

    notifier.event.assert_not_called()


def test_notifications_are_sent_while_online(
    make_service: MakeService, connection: list[str | None]
) -> None:
    service = make_service()
    notifier = spy(service)
    service.recovery = MagicMock(spec=NetworkRecovery)
    connection.extend(["timed out", None])

    service.check_network()
    notifier.flush.assert_not_called()
    service.check_network()

    notifier.flush.assert_called_once_with()


def test_notification_error_is_logged(
    make_service: MakeService, caplog: pytest.LogCaptureFixture
) -> None:
    service = make_service()
    notifier = spy(service)
    service.conditions = create_autospec(Conditions, instance=True)
    service.conditions.check.side_effect = ValueError("broken disk")  # type: ignore[attr-defined]
    notifier.flush.side_effect = ValueError("broken config")

    service.notify(online=True)  # one error doesn't stop the other

    assert messages(caplog) == [
        "Error with the notifications! broken disk",
        "Error with the notifications! broken config",
    ]


def test_conditions_are_checked_also_offline(
    make_service: MakeService, connection: list[str | None]
) -> None:
    service = make_service()
    service.conditions = create_autospec(Conditions, instance=True)
    service.recovery = MagicMock(spec=NetworkRecovery)
    connection.extend(["timed out", None])

    service.check_network()
    service.check_network()

    check = service.conditions.check
    assert check.call_args_list == [call(False), call(True)]  # type: ignore[attr-defined]


def test_photo_change_is_told(make_service: MakeService, refresher: MagicMock) -> None:
    service = make_service()
    notifier = spy(service)
    service.conditions = create_autospec(Conditions, instance=True)

    refresher.times = None  # e.g. a calibration pattern
    service.measured(1.0)
    notifier.photo_shown.assert_not_called()
    refresher.times = {Step.CONVERSION: 7.3}
    service.measured(1.0)

    notifier.photo_shown.assert_called_once_with()
    service.conditions.photo_shown.assert_called_once_with()  # type: ignore[attr-defined]


def test_problems_of_other_plugins_forgotten_at_the_start(
    make_service: MakeService, plugins: MagicMock
) -> None:
    ProblemStore().report(plugin(lambda frame, stop: None), "x")
    kept = plugin(lambda frame, stop: None)
    kept.folder = "kept"
    ProblemStore().report(kept, "y")
    plugins.return_value.enabled.return_value = [kept]
    service = make_service(PARTS["web"])

    service.start()
    service.shutdown()

    assert list(ProblemStore().problems()) == ["kept"]


# ------------------------------------------------------------ background prefetch


def test_prefetch_while_the_queue_has_room(make_service: MakeService) -> None:
    service = make_service()

    service.prefetch_photos()

    service.prefetcher.run.assert_called_once_with(  # type: ignore[attr-defined]
        ["prefetch"], idle=PREFETCH_IDLE, nice=INDEX_NICE
    )


def test_no_prefetch_offline_or_full(make_service: MakeService, tmp_path: Path) -> None:
    service = make_service(prefetch_photos="1")
    service.online = False
    service.prefetch_photos()
    service.online = True
    with PhotoIndex(tmp_path / "photos.db") as index:
        index.enqueue(Photo("a.jpg", "Local", datetime(2024, 5, 1)), QueueState.READY)
    service.prefetch_photos()

    service.prefetcher.run.assert_not_called()  # type: ignore[attr-defined]


def test_prefetch_off_empties_the_cache(
    make_service: MakeService, tmp_path: Path
) -> None:
    service = make_service(prefetch_photos="0")
    service.prefetch_photos()
    service.prefetcher.run.assert_not_called()  # type: ignore[attr-defined]
    with PhotoIndex(tmp_path / "photos.db") as index:
        entry = index.enqueue(
            Photo("a", "Local", datetime(2024, 5, 1)), QueueState.PENDING
        )
        index.set_ready(entry, "cache/photo_1.jpg", "", 1)
        index.set_shown(entry)

    service.prefetch_photos()

    service.prefetcher.run.assert_called_once()  # type: ignore[attr-defined]


def test_failed_prefetch_is_logged(
    make_service: MakeService, caplog: pytest.LogCaptureFixture
) -> None:
    service = make_service()
    service.prefetcher.run.return_value = 1  # type: ignore[attr-defined]

    service.prefetch_photos()

    assert messages(caplog) == ["Error of the background photo prefetch: broken"]


def test_prefetch_loop(
    make_service: MakeService,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = make_service()
    waits: list[float | None] = []

    def broken() -> None:
        raise ValueError("broken queue")

    def wait(seconds: float | None = None) -> bool:
        waits.append(seconds)
        service.stop()
        return True

    monkeypatch.setattr(service, "prefetch_photos", broken)
    monkeypatch.setattr(service.prefetch_wanted, "wait", wait)
    service.prefetch_wanted.set()
    service.run_prefetch()

    assert waits == [PREFETCH_CHECK]
    assert not service.prefetch_wanted.is_set()
    assert messages(caplog) == ["Error checking the prefetch queue! broken queue"]


def test_prefetch_after_a_photo_change(
    make_service: MakeService, refresher: MagicMock, tmp_path: Path
) -> None:
    service = make_service()
    refresher.run.return_value = 0
    refresher.times = {Step.CONVERSION: 7.3}
    (tmp_path / "photo.bmp").write_bytes(b"BM")

    service.start_update(("prepare",))

    assert service.prefetch_wanted.is_set()


def test_prefetch_when_the_internet_is_back(
    make_service: MakeService, connection: list[str | None]
) -> None:
    service = make_service()
    connection.extend(["timed out", None])

    service.check_network()
    assert not service.prefetch_wanted.is_set()
    service.check_network()

    assert service.prefetch_wanted.is_set()
