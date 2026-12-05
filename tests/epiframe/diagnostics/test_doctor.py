from datetime import datetime

import pytest

from epiframe.config.manager import ConfigManager
from epiframe.diagnostics import doctor
from epiframe.diagnostics.doctor import (
    CHECKS,
    Doctor,
    checked_at,
    grouped,
    lines,
    summary,
)
from epiframe.diagnostics.model import Level, Report, Result

MOMENT = datetime(2026, 12, 5, 15, 6)
OK = Result("Network", "Internet", Level.OK, "Connected")
SKIPPED = Result("Display", "I2C", Level.SKIPPED, "Used by Pimoroni displays only")
WARNING = Result("Network", "Wi-Fi power saving", Level.WARNING, "On", "Turn it off.")
ERROR = Result(
    "Display",
    "SPI",
    Level.ERROR,
    "Not enabled",
    "Enable it: sudo raspi-config nonint do_spi 0, then reboot.",
)


def report(*results: Result, level: Level = Level.OK) -> Report:
    return Report("v2.1.0", int(MOMENT.timestamp()), level, list(results))


def test_checks() -> None:
    names = [check.name for check in CHECKS]

    assert len(set(names)) == len(names)
    # the checks of a group are next to each other
    groups = [check.group for check in CHECKS]
    assert groups == sorted(groups, key=groups.index)


def test_run(config: ConfigManager, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[object] = []

    def diagnose(config: ConfigManager, checks: object) -> Report:
        calls.append(checks)
        return report()

    monkeypatch.setattr(doctor, "diagnose", diagnose)

    assert doctor.run(config) == report()
    assert calls == [CHECKS]


@pytest.mark.parametrize(
    ("results", "text"),
    [
        ((OK, SKIPPED), "Everything is OK"),
        ((ERROR, WARNING), "1 problem, 1 warning"),
        ((ERROR, ERROR, OK), "2 problems"),
        ((WARNING, WARNING), "2 warnings"),
    ],
)
def test_summary(results: tuple[Result, ...], text: str) -> None:
    assert summary(report(*results)) == text


def test_checked_at() -> None:
    assert checked_at(report()) == "2026-12-05 15:06"


def test_grouped() -> None:
    assert grouped([SKIPPED, OK, ERROR, WARNING]) == [
        ("Display", [SKIPPED, ERROR]),
        ("Network", [OK, WARNING]),
    ]


def test_lines() -> None:
    text = lines(report(ERROR, SKIPPED, OK, WARNING, level=Level.ERROR), columns=80)

    assert text == [
        "ePiframe v2.1.0 diagnostics, 2026-12-05 15:06",
        "",
        "Display",
        "  [FAIL] SPI                 Not enabled",
        "                             -> Enable it: sudo raspi-config nonint do_spi 0,",
        "                                then reboot.",
        "  [ -  ] I2C                 Used by Pimoroni displays only",
        "",
        "Network",
        "  [ OK ] Internet            Connected",
        "  [WARN] Wi-Fi power saving  On",
        "                             -> Turn it off.",
        "",
        "1 problem, 1 warning",
    ]


def test_lines_keep_a_readable_width_on_a_narrow_terminal() -> None:
    hint = lines(report(ERROR), columns=20)[4:]

    assert all(len(line) <= len(hint[0]) for line in hint)
    assert len(hint[0]) >= 40


def test_lines_default_width(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "200")

    assert lines(report(ERROR))[4].endswith("then reboot.")


def test_lines_without_results() -> None:
    assert lines(report()) == [
        "ePiframe v2.1.0 diagnostics, 2026-12-05 15:06",
        "",
        "Everything is OK",
    ]


@pytest.mark.parametrize(
    ("level", "code"), [(Level.OK, 0), (Level.WARNING, 0), (Level.ERROR, 1)]
)
def test_doctor(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch, level: Level, code: int
) -> None:
    said: list[str] = []
    monkeypatch.setattr(doctor, "run", lambda config: report(OK, level=level))

    assert Doctor(config, said.append).run() == code

    assert said[0] == "Checking the frame..."
    assert said[1:] == lines(report(OK, level=level))
