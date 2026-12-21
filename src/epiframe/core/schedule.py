"""Weekly working hours of the frame (``start_times`` / ``stop_times`` settings).

Both settings have one ``HH:MM`` value per day, Monday first. ``-`` as a start
time means the frame does not start that day; ``-`` as a stop time means it keeps
working until midnight and, if it starts the next day too, until that start. A
stop before the start is on the next day (from 18:00 to 1:00).

A time may follow the sun: ``sunrise`` or ``sunset``, also with a shift
(``sunset+0:30``, ``sunrise-1:00``), at the coordinates of the weather settings. A
stop that follows the sun can then come before the start on some days of the year
(from 7:00 to ``sunrise`` in the summer): the frame doesn't work on those days.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from epiframe.core.sun import Place, sun_hours

NO_TIME = "-"
TIME_FORMAT = "%H:%M"
DELIMITER = ","
DAYS = 7
DAY = timedelta(days=1)
SUNRISE, SUNSET = "sunrise", "sunset"
# without the place and the day: is the stop on the next day?
USUAL_SUN = {SUNRISE: timedelta(hours=6), SUNSET: timedelta(hours=18)}
SUN_TIME = re.compile(rf"({SUNRISE}|{SUNSET})(?:([+-])(\d{{1,2}}:\d{{2}}))?")
NO_PLACE = (
    "sunrise and sunset need the latitude and the longitude of the frame"
    " (lat and lon, [Weather])!"
)


def parse_clock(value: str) -> time:
    """Parse ``HH:MM``; raise ``ValueError`` otherwise."""
    return datetime.strptime(value.strip(), TIME_FORMAT).time()


def check_clock(value: str) -> None:
    """Configuration check of a time of the day."""
    try:
        parse_clock(value)
    except ValueError:
        raise ValueError("it must be a time like 20:00") from None


def _since_midnight(clock: time) -> timedelta:
    return timedelta(hours=clock.hour, minutes=clock.minute)


@dataclass(frozen=True)
class ClockTime:
    """The same time every day."""

    clock: timedelta  # since midnight

    @property
    def usual(self) -> timedelta:
        return self.clock

    def on(self, day: date, place: Place | None) -> datetime:
        return datetime.combine(day, time()) + self.clock


@dataclass(frozen=True)
class SunTime:
    """A time that follows the sun."""

    event: str  # SUNRISE or SUNSET
    shift: timedelta = timedelta()

    @property
    def usual(self) -> timedelta:
        return USUAL_SUN[self.event] + self.shift

    def on(self, day: date, place: Place | None) -> datetime:
        if place is None:
            raise ValueError(NO_PLACE)
        sun = sun_hours(day, place)[self.event == SUNSET]
        local = sun.astimezone().replace(tzinfo=None, second=0, microsecond=0)
        midnight = datetime.combine(day, time())
        # in the polar summer it may be on another day
        return min(max(local, midnight), midnight + DAY) + self.shift


DayTime = ClockTime | SunTime


def parse_time(value: str) -> DayTime | None:
    """Parse ``HH:MM``, ``sunset+0:30`` or ``-`` (``None``); raise ``ValueError``
    otherwise."""
    text = value.strip().lower()
    if text == NO_TIME:
        return None
    sun = SUN_TIME.fullmatch("".join(text.split()))
    if sun is None:
        return ClockTime(_since_midnight(parse_clock(text)))
    event, sign, shift = sun.groups()
    if shift is None:
        return SunTime(event)
    delta = _since_midnight(parse_clock(shift))
    return SunTime(event, -delta if sign == "-" else delta)


def _parse_week(values: Sequence[str]) -> tuple[DayTime | None, ...]:
    if len(values) != DAYS:
        raise ValueError(f"{DAYS} values (one per day) are needed, got {len(values)}!")
    return tuple(parse_time(value) for value in values)


@dataclass(frozen=True)
class WeeklySchedule:
    """Start and stop time of each day of the week (Monday first)."""

    starts: tuple[DayTime | None, ...]
    stops: tuple[DayTime | None, ...]
    place: Place | None = None  # for the times that follow the sun

    @classmethod
    def from_strings(
        cls,
        starts: Sequence[str],
        stops: Sequence[str],
        coordinates: tuple[str, str] = ("", ""),
    ) -> "WeeklySchedule":
        """Raise ``ValueError`` if a value is wrong, or the (latitude, longitude)
        that the times need."""
        times = _parse_week(starts), _parse_week(stops)
        if not any(isinstance(moment, SunTime) for moment in times[0] + times[1]):
            return cls(*times)
        try:
            return cls(*times, Place.from_strings(*coordinates))
        except ValueError as error:
            raise ValueError(NO_PLACE) from error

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
        without work that day the stop is not after the start."""
        start, stop = self.starts[day.weekday()], self.stops[day.weekday()]
        if start is None:
            return datetime.max, datetime.min
        begin = start.on(day, self.place)
        if stop is None:
            return begin, self._next_start_or_midnight(day + DAY)
        overnight = stop.usual < start.usual
        return begin, stop.on(day + DAY if overnight else day, self.place)

    def _next_start_or_midnight(self, day: date) -> datetime:
        start = self.starts[day.weekday()]
        return start.on(day, self.place) if start else datetime.combine(day, time())


def verify(values: list[str]) -> None:
    """Config check of the ``[start_times, stop_times, lat, lon]`` values."""
    starts, stops, latitude, longitude = values
    WeeklySchedule.from_strings(
        starts.split(DELIMITER), stops.split(DELIMITER), (latitude, longitude)
    )
