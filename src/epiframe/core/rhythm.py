"""The rhythm of the photo changes: every ``slide_interval`` seconds after the last
one, or at the times of ``change_times`` (``7:00,19:00``; ``*:00`` is every full
hour), both within the working hours only."""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from itertools import islice
from typing import Protocol

from epiframe.core.schedule import DAY, DAYS, DELIMITER, WeeklySchedule, parse_clock

EVERY_HOUR = re.compile(r"\*:(\d{2})")
HOURS_A_DAY = 24
SHORTEST = timedelta(minutes=3)  # between two changes, as the shortest slide_interval


def local(moment: datetime) -> datetime:
    """``moment`` as a naive local time (what :class:`WeeklySchedule` uses)."""
    return moment.astimezone().replace(tzinfo=None)


class Rhythm(Protocol):
    def after_photo(self, changed: datetime) -> datetime | None:
        """When the photo shown at ``changed`` has its time (maybe out of the
        working hours)."""

    def after_hold(self, end: datetime) -> datetime | None:
        """The first photo change when the photo was on hold until ``end``."""

    def next(self, now: datetime) -> datetime | None:
        """The next photo change when ``now`` is out of the working hours.
        ``None``: never."""


@dataclass(frozen=True)
class ByInterval:
    interval: timedelta
    schedule: WeeklySchedule

    def after_photo(self, changed: datetime) -> datetime:
        return changed + self.interval

    def after_hold(self, end: datetime) -> datetime:
        return end

    def next(self, now: datetime) -> datetime | None:
        try:
            return self.schedule.next_start(local(now))
        except ValueError:
            return None


@dataclass(frozen=True)
class AtTimes:
    times: tuple[time, ...]
    schedule: WeeklySchedule
    multiplier: int = 1  # the photo stays that many times

    def after_photo(self, changed: datetime) -> datetime | None:
        return self._nth(changed, self.multiplier)

    def after_hold(self, end: datetime) -> datetime | None:
        return self._nth(end - timedelta(microseconds=1), 1)  # also at the end

    def next(self, now: datetime) -> datetime | None:
        return self._nth(now, 1)

    def _nth(self, moment: datetime, number: int) -> datetime | None:
        times = self._after(local(moment), (DAYS + 1) * number)
        return next(islice(times, number - 1, None), None)

    def _after(self, moment: datetime, days: int) -> Iterator[datetime]:
        """The changes after ``moment`` on the next ``days``."""
        for day in range(days):
            for clock in self.times:
                change = datetime.combine(moment.date() + day * DAY, clock)
                if change > moment and self.schedule.is_active(change):
                    yield change.astimezone()


def parse_times(text: str) -> tuple[time, ...]:
    """The times of ``change_times`` in order (none when it is empty); raise
    ``ValueError`` if they are wrong or too close to each other."""
    values = [value.strip() for value in text.split(DELIMITER)] if text.strip() else []
    times = sorted({clock for value in values for clock in _parse(value)})
    _check_distance(times)
    return tuple(times)


def _parse(value: str) -> Iterator[time]:
    every_hour = EVERY_HOUR.fullmatch(value)
    if every_hour is None:
        yield parse_clock(value)
        return
    for hour in range(HOURS_A_DAY):
        yield time(hour, int(every_hour[1]))


def _check_distance(times: Sequence[time]) -> None:
    moments = [timedelta(hours=clock.hour, minutes=clock.minute) for clock in times]
    following = [*moments[1:], *(moment + DAY for moment in moments[:1])]
    for moment, after in zip(moments, following, strict=True):
        if after - moment < SHORTEST:
            raise ValueError("There must be at least 3 minutes between two changes!")
