"""The cadence of a plugin's photo source: when its pictures are shown.

Settings of ePiframe for each source plugin (``cadence_<folder>.cfg`` in the
plugins folder, the help in ``cadence.default``; the *Cadence* tab of the
plugin page): with the other photos (as without them), one picture between a
number of other photos (e.g. the star map every 4th picture), or only its
pictures; all within optional weekly hours (the format of ``start_times`` /
``stop_times``, the sun too). The photo change picks by them
(:mod:`epiframe.update.cadence`).
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from epiframe.config.base import ConfigBase
from epiframe.config.property import ConfigProperty, CrossCheck, PropertyType
from epiframe.core.schedule import DAYS, DELIMITER, WeeklySchedule, parse_time

DEFAULT_FILE = Path(__file__).with_name("cadence.default")
PREFIX = "cadence_"
CADENCE_SECTION = "Cadence"


class Mode(StrEnum):
    """How the pictures of the source are shown (``cadence`` setting)."""

    WITH = "with"  # among the other photos
    BETWEEN = "between"  # one after every_photos other photos
    INSTEAD = "instead"  # only its pictures, within its hours

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]


class Settings(Protocol):
    def get(self, name: str) -> str: ...

    def getint(self, name: str) -> int: ...


class Located(Protocol):
    """What has a cadence (:class:`~epiframe.plugins.base.Plugin`)."""

    @property
    def path(self) -> Path: ...

    @property
    def folder(self) -> str: ...


def week(value: str) -> list[str]:
    """The 7 times of a ``cadence_from`` / ``cadence_to`` value (one for every
    day, or one per day); raise ``ValueError``."""
    times = [part.strip() for part in value.split(DELIMITER)]
    if len(times) == 1:
        times *= DAYS
    if len(times) != DAYS:
        raise ValueError(f"one time or {DAYS} (one per day) are needed")
    for time in times:
        parse_time(time)
    return times


def check_hours(values: list[str]) -> None:
    """Config check of ``[cadence_from, cadence_to]``: both empty or both times."""
    start, stop = values
    if bool(start.strip()) != bool(stop.strip()):
        raise ValueError("cadence_from and cadence_to are both needed (or none)")
    if start.strip():
        week(start)
        week(stop)


class CadenceConfig(ConfigBase):
    """``cadence_<folder>.cfg`` of a source plugin (made at the first use)."""

    def __init__(self, path: str | Path) -> None:
        super().__init__(path, DEFAULT_FILE)

    def load_settings(self) -> list[ConfigProperty]:
        hours = CrossCheck(check_hours, ("cadence_from", "cadence_to"))
        return [
            ConfigProperty("cadence", possible=Mode.values()),
            ConfigProperty(
                "every_photos",
                PropertyType.INTEGER,
                min_value=1,
                dependency="cadence",
                dependency_value=Mode.BETWEEN.value,
            ),
            ConfigProperty("cadence_from", not_empty=False, cross_check=hours),
            ConfigProperty("cadence_to", not_empty=False, cross_check=hours),
        ]


def cadence_name(folder: str) -> str:
    """The name of the cadence file of the plugin in ``folder``."""
    return f"{PREFIX}{folder}.cfg"


def cadence_file(plugin: Located) -> Path:
    """The cadence settings of ``plugin`` (in the plugins folder)."""
    return plugin.path.parent / cadence_name(plugin.folder)


@dataclass(frozen=True)
class Cadence:
    """The cadence of a source; without ``hours`` at any time."""

    mode: Mode = Mode.WITH
    every: int = 3
    hours: tuple[tuple[str, ...], tuple[str, ...]] | None = None

    @classmethod
    def of(cls, plugin: Located) -> "Cadence":
        """The cadence of ``plugin`` (the default without its file: no file is
        made at every photo change)."""
        path = cadence_file(plugin)
        return cls.from_config(CadenceConfig(path)) if path.is_file() else cls()

    @classmethod
    def from_config(cls, config: Settings) -> "Cadence":
        start, stop = config.get("cadence_from"), config.get("cadence_to")
        hours = (tuple(week(start)), tuple(week(stop))) if start.strip() else None
        return cls(Mode(config.get("cadence")), config.getint("every_photos"), hours)

    def active(self, now: datetime, coordinates: tuple[str, str]) -> bool:
        """Whether its pictures may be shown at ``now`` (local time); raise
        ``ValueError`` when the sun is in the hours without a place."""
        if self.hours is None:
            return True
        schedule = WeeklySchedule.from_strings(*self.hours, coordinates)
        return schedule.is_active(now)
