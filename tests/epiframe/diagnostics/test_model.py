import logging

import pytest

from epiframe.config.manager import ConfigManager
from epiframe.diagnostics.model import (
    Check,
    CheckFunction,
    Finding,
    Level,
    Report,
    Result,
    diagnose,
    error,
    ok,
    run_check,
    skipped,
    warning,
)
from epiframe.version import VERSION


def test_findings() -> None:
    assert ok("Fine") == Finding(Level.OK, "Fine")
    assert skipped("Not used") == Finding(Level.SKIPPED, "Not used")
    assert warning("Low", "Add") == Finding(Level.WARNING, "Low", "Add")
    assert error("Gone", "Fix") == Finding(Level.ERROR, "Gone", "Fix")


def test_levels_from_the_best_to_the_worst() -> None:
    ranks = [level.rank for level in (Level.SKIPPED, Level.OK, Level.WARNING)]

    assert ranks == [0, 1, 2]
    assert Level.ERROR.rank == len(Level) - 1


def test_run_check(config: ConfigManager) -> None:
    check = Check("Group", "Name", lambda _: warning("Low", "Add"))

    assert run_check(check, config) == Result(
        "Group", "Name", Level.WARNING, "Low", "Add"
    )


def test_a_failing_check_is_an_error(
    config: ConfigManager, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(_: ConfigManager) -> Finding:
        raise RuntimeError("bug")

    with caplog.at_level(logging.ERROR):
        result = run_check(Check("Group", "Broken", broken), config)

    assert result.level == Level.ERROR
    assert result.message == "The check failed: RuntimeError('bug')"
    assert "GitHub" in result.hint
    assert "The Broken check failed!" in caplog.text


def test_diagnose(config: ConfigManager) -> None:
    checks = [
        Check("A", "first", lambda _: ok("1")),
        Check("A", "second", lambda _: error("2", "fix")),
        Check("B", "third", lambda _: skipped("3")),
    ]

    report = diagnose(config, checks, now=1000.5)

    assert report == Report(
        VERSION,
        1000,
        Level.ERROR,
        [
            Result("A", "first", Level.OK, "1"),
            Result("A", "second", Level.ERROR, "2", "fix"),
            Result("B", "third", Level.SKIPPED, "3"),
        ],
    )
    assert report.count(Level.ERROR) == 1
    assert report.count(Level.WARNING) == 0


def returns(finding: Finding) -> CheckFunction:
    return lambda _: finding


@pytest.mark.parametrize(
    ("findings", "level"),
    [
        ([], Level.OK),
        ([skipped("x")], Level.OK),
        ([ok("x"), warning("y", "z")], Level.WARNING),
    ],
)
def test_report_level(
    config: ConfigManager, findings: list[Finding], level: Level
) -> None:
    checks = [Check("A", str(index), returns(f)) for index, f in enumerate(findings)]

    report = diagnose(config, checks)

    assert report.level == level
    assert report.time > 0
