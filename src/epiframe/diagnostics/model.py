"""The results of the diagnostics and how the checks are run."""

import enum
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from epiframe.config.manager import ConfigManager
from epiframe.core.logs import get_logger
from epiframe.version import VERSION
from epiframe.web.api import doc

WORKERS = 8  # checks run at the same time (the network ones wait for answers)

log = get_logger("diagnostics")


class Level(enum.StrEnum):
    """What a check found, from the best to the worst (skipped: not applicable)."""

    SKIPPED = "skipped"
    OK = "ok"
    WARNING = "warning"
    ERROR = "error"

    @property
    def rank(self) -> int:
        return list(Level).index(self)


@dataclass(frozen=True)
class Finding:
    """What a check function returns."""

    level: Level
    message: str
    hint: str = ""


def ok(message: str) -> Finding:
    return Finding(Level.OK, message)


def skipped(message: str) -> Finding:
    return Finding(Level.SKIPPED, message)


def warning(message: str, hint: str) -> Finding:
    return Finding(Level.WARNING, message, hint)


def error(message: str, hint: str) -> Finding:
    return Finding(Level.ERROR, message, hint)


CheckFunction = Callable[[ConfigManager], Finding]


@dataclass(frozen=True)
class Check:
    group: str
    name: str
    run: CheckFunction


@dataclass(frozen=True)
class Result:
    """The result of one check."""

    group: str = field(metadata=doc("Part of the frame, e.g. Display"))
    name: str = field(metadata=doc("What was checked, e.g. SPI"))
    level: Level = field(
        metadata=doc("ok, warning, error or skipped (doesn't apply to this frame)")
    )
    message: str = field(metadata=doc("What the check found"))
    hint: str = field(default="", metadata=doc("How to fix a problem, empty: none"))


@dataclass(frozen=True)
class Report:
    """The results of all checks."""

    version: str = field(metadata=doc("ePiframe version"))
    time: int = field(metadata=doc("When the checks ran (Unix time)"))
    level: Level = field(metadata=doc("The worst result: ok, warning or error"))
    results: list[Result]

    def count(self, level: Level) -> int:
        return sum(result.level == level for result in self.results)


def run_check(check: Check, config: ConfigManager) -> Result:
    """Run ``check``; a check that fails is an error result."""
    try:
        finding = check.run(config)
    except Exception as exception:  # one broken check mustn't stop the others
        log.exception(f"The {check.name} check failed!")
        finding = error(
            f"The check failed: {exception!r}",
            "Please report it on GitHub (ePiframe issues) with the log.",
        )
    return Result(check.group, check.name, finding.level, finding.message, finding.hint)


def diagnose(
    config: ConfigManager, checks: Sequence[Check], now: float | None = None
) -> Report:
    """Run ``checks`` (several at a time) and collect the results in order."""
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(lambda check: run_check(check, config), checks))
    levels = [Level.OK, *(result.level for result in results)]
    worst = max(levels, key=lambda level: level.rank)
    return Report(VERSION, int(time.time() if now is None else now), worst, results)
