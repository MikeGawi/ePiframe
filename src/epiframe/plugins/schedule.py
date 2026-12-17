"""When a plugin refreshes its data (:meth:`epiframe.plugins.base.Plugin.schedule`).

A schedule is every N minutes, at times of the day (``7:00``, ``sunrise``,
``sunset-0:30``: the format of ``start_times``, the sun at the coordinates of the
weather settings) or both. The service refreshes every plugin with a schedule
once at its start, then at the times of the schedule.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from epiframe.core.rhythm import local
from epiframe.core.schedule import DAY, DayTime, parse_time
from epiframe.core.sun import Place

SHORTEST = timedelta(minutes=1)


@dataclass(frozen=True)
class Schedule:
    """When :meth:`~epiframe.plugins.base.Plugin.refresh` is called."""

    every: timedelta | None = None  # after the last refresh, at least a minute
    at: tuple[str, ...] = ()  # times of the day: "0:00", "sunrise", "sunset+1:00"

    def times(self) -> tuple[DayTime, ...]:
        """The times of the day; raise ``ValueError`` if one is wrong."""
        times = tuple(parse_time(value) for value in self.at)
        if None in times:
            raise ValueError(f"No time of the day: {self.at}")
        return times  # type: ignore[return-value]

    def check(self) -> None:
        """Raise ``ValueError`` if the schedule is wrong or empty."""
        if self.every is None and not self.at:
            raise ValueError("A schedule needs 'every' or 'at'")
        if self.every is not None and self.every < SHORTEST:
            raise ValueError(f"A refresh every {self.every} is too often")
        self.times()

    def following(self, last: datetime, place: Place | None = None) -> datetime | None:
        """The first refresh after the one at ``last`` (aware); ``None`` without
        one (a time that follows the sun without the ``place``: ``ValueError``)."""
        moments = [last + self.every] if self.every is not None else []
        moments += [_next_time(clock, last, place) for clock in self.times()]
        return min(moments, default=None)


def _next_time(clock: DayTime, after: datetime, place: Place | None) -> datetime:
    """The first ``clock`` time after ``after`` (aware, local). A shift of the sun
    is less than a day: two days later it is always after."""
    moment = local(after)
    days = (moment.date() + number * DAY for number in range(-1, 3))
    return min(
        found for found in (clock.on(day, place) for day in days) if found > moment
    ).astimezone()
