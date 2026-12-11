"""How long the ``hold`` command keeps the photo on the display."""

import re
from datetime import UTC, datetime, time, timedelta

from epiframe.core.rhythm import local
from epiframe.core.schedule import DAY, parse_clock

FOREVER = datetime.max.replace(tzinfo=UTC)  # until it is resumed
TOMORROW = "tomorrow"
DURATION = re.compile(r"(?:(\d{1,3})d)?(?:(\d{1,3})h)?(?:(\d{1,5})m(?:in)?)?")


def hold_end(text: str, now: datetime) -> datetime:
    """The end of the hold: ``2h``, ``1d12h`` or ``30m`` from ``now``, at ``18:00``
    (today or tomorrow), ``tomorrow`` (from midnight) or :data:`FOREVER` without
    ``text``. Raise ``ValueError`` otherwise."""
    value = "".join(text.lower().split())
    if not value:
        return FOREVER
    if value == TOMORROW:
        return (datetime.combine(local(now), time()) + DAY).astimezone()
    return _at(value, now) if ":" in value else now + _duration(value)


def _at(value: str, now: datetime) -> datetime:
    """The next time the clock shows ``value``."""
    today = datetime.combine(local(now), parse_clock(value))
    return (today if today > local(now) else today + DAY).astimezone()


def _duration(value: str) -> timedelta:
    found = DURATION.fullmatch(value)
    days, hours, minutes = found.groups(default="0") if found else ("0",) * 3
    duration = timedelta(days=int(days), hours=int(hours), minutes=int(minutes))
    if not duration:
        raise ValueError(f"Not a time: {value}")
    return duration
