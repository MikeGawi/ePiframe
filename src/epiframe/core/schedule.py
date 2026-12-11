"""Weekly working hours of the frame (``start_times`` / ``stop_times`` settings).

Both settings have one ``HH:MM`` value per day, Monday first. ``-`` as a start
time means the frame does not start that day; ``-`` as a stop time means it keeps
working until midnight and, if it starts the next day too, until that start. A
stop before the start is on the next day (from 18:00 to 1:00).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

NO_TIME = "-"
TIME_FORMAT = "%H:%M"
DELIMITER = ","
DAYS = 7
DAY = timedelta(days=1)


def parse_clock(value: str) -> time:
    """Parse ``HH:MM``; raise ``ValueError`` otherwise."""
    return datetime.strptime(value.strip(), TIME_FORMAT).time()


def parse_time(value: str) -> time | None:
    """Parse ``HH:MM`` (``None`` for ``-``); raise ``ValueError`` otherwise."""
    return None if value.strip() == NO_TIME else parse_clock(value)


def _parse_week(values: Sequence[str]) -> tuple[time | None, ...]:
    if len(values) != DAYS:
        raise ValueError(f"{DAYS} values (one per day) are needed, got {len(values)}!")
    return tuple(parse_time(value) for value in values)


@dataclass(frozen=True)
class WeeklySchedule:
    """Start and stop time of each day of the week (Monday first)."""

    starts: tuple[time | None, ...]
    stops: tuple[time | None, ...]

    @classmethod
    def from_strings(
        cls, starts: Sequence[str], stops: Sequence[str]
    ) -> "WeeklySchedule":
        return cls(_parse_week(starts), _parse_week(stops))

    def is_active(self, now: datetime | None = None) -> bool:
        """Return whether the frame should work at ``now`` (local time)."""
        now = now or datetime.now()
        today = now.date()
        return any(
            start <= now < stop
            for start, stop in map(self._hours, (today - DAY, today))
        )

    def next_start(self, now: datetime | None = None) -> datetime:
        """Return the first start after ``now`` as an aware local time.

        Raise ``ValueError`` when no day has a start time.
        """
        now = now or datetime.now()
        for offset in range(DAYS + 1):
            start, stop = self._hours(now.date() + offset * DAY)
            if now < start < stop:
                return start.astimezone()
        raise ValueError("No start time is set for any day!")

    def _hours(self, day: date) -> tuple[datetime, datetime]:
        """When the work of ``day`` starts and stops (maybe on the next day);
        without work that day the two are the same."""
        midnight = datetime.combine(day, time())
        start = self.starts[day.weekday()]
        if start is None:
            return midnight, midnight
        begin = datetime.combine(day, start)
        stop = self.stops[day.weekday()]
        if stop is None:
            return begin, self._next_start_or_midnight(day + DAY)
        end = datetime.combine(day, stop)
        return begin, end + DAY if stop < start else end

    def _next_start_or_midnight(self, day: date) -> datetime:
        return datetime.combine(day, self.starts[day.weekday()] or time())


def verify(values: list[str]) -> None:
    """Config check of the ``[start_times, stop_times]`` values."""
    WeeklySchedule.from_strings(values[0].split(DELIMITER), values[1].split(DELIMITER))
