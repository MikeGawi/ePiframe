import logging
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, create_autospec

import pytest

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.core.releases import Release
from epiframe.core.system import Usage
from epiframe.notify.conditions import GIBIBYTE, Conditions, Readings, outage_text
from epiframe.notify.digest import digest_due, library_text
from epiframe.notify.memory import Memory
from epiframe.notify.notifier import Kind, Notifier
from epiframe.service.frame import Frame

ALL = ("notify_offline", "notify_disk", "notify_temperature", "notify_version")
NOON = datetime(2026, 12, 20, 12)


class Pi:
    """The readings of a frame where all is fine."""

    def __init__(self) -> None:
        self.free = 10.0  # GiB of 20
        self.celsius: float | None = 50.0
        self.release: Release | None = None
        self.time = NOON
        self.no_disk = False

    def disk(self, _: Path) -> Usage | None:
        total = 20 * GIBIBYTE
        if self.no_disk:
            return None
        return Usage(total - int(self.free * GIBIBYTE), total)

    def seconds(self) -> float:
        return (self.time - NOON).total_seconds()

    def readings(self) -> Readings:
        return Readings(
            self.disk,
            lambda: self.celsius,
            lambda: self.release,
            self.seconds,
            lambda: self.time,
        )


@pytest.fixture
def pi() -> Pi:
    return Pi()


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ConfigManager:
    monkeypatch.chdir(tmp_path)
    found = ConfigManager(tmp_path / "config.cfg", paths.CONFIG_FILE_DEFAULT)
    for name in ALL:
        found.set(name, "1")
    return found


@pytest.fixture
def frame(config: ConfigManager) -> MagicMock:
    found: MagicMock = create_autospec(Frame, instance=True)
    found.config = config
    found.next_update = None
    found.temperature_text.side_effect = lambda celsius: f"{celsius:.0f} C"
    return found


@pytest.fixture
def notifier() -> MagicMock:
    found: MagicMock = create_autospec(Notifier, instance=True)
    found.problems.return_value = {}
    return found


@pytest.fixture
def conditions(frame: MagicMock, notifier: MagicMock, pi: Pi) -> Conditions:
    return Conditions(frame, notifier, pi.readings())


def minutes(conditions: Conditions, pi: Pi, count: int, online: bool = True) -> None:
    for _ in range(count):
        conditions.check(online)
        pi.time += timedelta(minutes=1)


def test_nothing_to_tell(conditions: Conditions, notifier: MagicMock, pi: Pi) -> None:
    minutes(conditions, pi, 30)
    assert notifier.method_calls == []


def test_all_off(
    conditions: Conditions, notifier: MagicMock, pi: Pi, config: ConfigManager
) -> None:
    for name in ALL:
        config.set(name, "0")
    pi.free, pi.celsius, pi.release = 0.1, 90, Release("v9.0.0", "u")
    minutes(conditions, pi, 15, online=False)
    minutes(conditions, pi, 15)
    assert notifier.method_calls == []


# ------------------------------------------------------------------- connection


def test_offline(conditions: Conditions, notifier: MagicMock, pi: Pi) -> None:
    minutes(conditions, pi, 1)
    minutes(conditions, pi, 9, online=False)  # too short
    minutes(conditions, pi, 1)
    minutes(conditions, pi, 38, online=False)
    assert notifier.method_calls == []
    minutes(conditions, pi, 2)

    notifier.event.assert_called_once_with(
        "offline",
        "the internet connection is back: offline 12:11-12:49 (38 minutes)",
        detail="38",
    )


def test_outage_over_midnight() -> None:
    text = outage_text(NOON, NOON + timedelta(days=1))
    assert "offline 20.12 12:00-21.12 12:00 (1440 minutes)" in text


# --------------------------------------------------------- disk and temperature


def test_disk(conditions: Conditions, notifier: MagicMock, pi: Pi) -> None:
    pi.free = 1.5  # less than 10 % of 20 GiB, but more than 1 GiB
    minutes(conditions, pi, 1)
    pi.free = 0.9
    minutes(conditions, pi, 3)
    pi.free = 1.1  # no flapping at the limit
    minutes(conditions, pi, 1)
    pi.no_disk = True  # unknown: no change
    minutes(conditions, pi, 1)
    pi.no_disk = False
    notifier.problem.assert_called_once_with(Kind.DISK, "0.9 GiB free of 20.0 GiB")
    notifier.resolved.assert_not_called()
    pi.free = 1.3
    minutes(conditions, pi, 2)
    notifier.resolved.assert_called_once_with(Kind.DISK)


def test_heat(conditions: Conditions, notifier: MagicMock, pi: Pi) -> None:
    pi.celsius = 82
    minutes(conditions, pi, 9)
    pi.celsius = 79  # a short rest starts the time again
    minutes(conditions, pi, 1)
    pi.celsius = 82
    minutes(conditions, pi, 10)
    notifier.problem.assert_not_called()
    minutes(conditions, pi, 2)
    notifier.problem.assert_called_once_with(Kind.HEAT, "82 C")
    for celsius in (76, None):
        pi.celsius = celsius
        minutes(conditions, pi, 1)
    notifier.resolved.assert_not_called()
    pi.celsius = 74
    minutes(conditions, pi, 2)
    notifier.resolved.assert_called_once_with(Kind.HEAT)


def test_turned_off_during_a_problem(
    conditions: Conditions, notifier: MagicMock, pi: Pi, config: ConfigManager
) -> None:
    pi.free = 0.5
    minutes(conditions, pi, 1)
    config.set("notify_disk", "0")
    minutes(conditions, pi, 2)
    notifier.drop.assert_called_once_with(Kind.DISK)
    notifier.resolved.assert_not_called()


# ------------------------------------------------------------------ once a day


def test_release_once(
    conditions: Conditions, notifier: MagicMock, pi: Pi, frame: MagicMock
) -> None:
    pi.release = Release("v2.6.0", "https://example.com/2.6")
    minutes(conditions, pi, 2)
    Conditions(frame, notifier, pi.readings()).check(True)  # after a restart
    notifier.event.assert_called_once_with(
        "new_version",
        "ePiframe v2.6.0 is available: https://example.com/2.6",
        detail="v2.6.0",
    )


def test_daily_summary(
    frame: MagicMock, notifier: MagicMock, pi: Pi, config: ConfigManager
) -> None:
    config.set("notify_digest", "12:30")
    conditions = Conditions(frame, notifier, pi.readings())
    conditions.photo_shown()
    conditions.photo_shown()
    minutes(conditions, pi, 30)
    notifier.event.assert_not_called()
    conditions = Conditions(frame, notifier, pi.readings())  # a restart
    conditions.check(False)  # offline: later
    notifier.event.assert_not_called()
    frame.next_update = datetime(2026, 12, 21, 7)
    minutes(conditions, pi, 5)

    notifier.event.assert_called_once_with(
        "daily_summary",
        "daily summary: 2 photos shown; the next photo 21.12 07:00;"
        " 0 photos in the library; 10.0 GiB free of 20.0 GiB; 50 C; no problems",
    )
    # the next day, with nothing known of the system
    pi.time += timedelta(days=1)
    pi.no_disk, pi.celsius, frame.next_update = True, None, None
    notifier.problems.return_value = {"the photo change failed": "x"}
    conditions.check(True)
    assert notifier.event.call_args.args[1] == (
        "daily summary: 0 photos shown; 0 photos in the library;"
        " problems: the photo change failed"
    )


def test_photos_not_counted_without_the_summary(conditions: Conditions) -> None:
    conditions.photo_shown()
    assert not Path(paths.NOTIFY_FILE).exists()


def test_digest_time() -> None:
    assert not digest_due("", "", NOON)
    assert not digest_due("12:01", "", NOON)
    assert digest_due("12:00", "2026-12-19", NOON)
    assert not digest_due("12:00", "2026-12-20", NOON)


def test_library_text() -> None:
    assert library_text(1, None) == "1 photo in the library"
    assert library_text(5, None) == "5 photos in the library"
    assert library_text(5, 5) == "5 photos in the library"
    assert library_text(5, 2) == "5 photos in the library (+3)"
    assert library_text(5, 7) == "5 photos in the library (-2)"


# --------------------------------------------------------------------- memory


@pytest.mark.parametrize("content", ["", "[]", "{}", '{"photos": "x"}'])
def test_damaged_memory(content: str) -> None:
    Path(paths.NOTIFY_FILE).write_text(content)
    assert Memory.load() == Memory()


def test_memory() -> None:
    memory = Memory("v1", "2026-12-20", 3, 10)
    memory.save()
    assert Memory.load() == memory


def test_memory_that_cant_be_saved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="epiframe")
    (tmp_path / "file").touch()
    monkeypatch.setattr(paths, "NOTIFY_FILE", str(tmp_path / "file" / "x.json"))
    Memory().save()
    assert "Can't save the state of the notifications" in caplog.text
