"""When the photo changes next.

:class:`Timetable` keeps the time of the last photo change in a small file on the
SD card (``paths.SCHEDULE_FILE``, written once per change), so a restart of the
service or a power cut goes on with the photo on the display instead of changing
it. The next change follows from that time, the settings and the working hours;
it is a time of the clock, not a countdown: when a Raspberry Pi (without a battery
clock) gets the right time from the internet after the start, an overdue change is
noticed within a minute.

The photo can be on hold (the ``hold`` command): until a time, or until it is
resumed. That is kept in the file too.
"""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger
from epiframe.core.rhythm import Rhythm, local
from epiframe.core.schedule import WeeklySchedule
from epiframe.service.hold import FOREVER

RESUMED_BY_HAND = "forever"  # the end of such a hold in the file

log = get_logger("service")


class Timetable:
    """The last photo change (aware times), kept in the file ``path``."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self.changed: datetime | None = None  # None: change the photo now
        # the end of the last hold (maybe long ago; FOREVER: until it is resumed)
        self.held_until: datetime | None = None
        # no scheduled change before it (the start of the service, a failed change)
        self.earliest: datetime | None = None
        self.longest_wait = timedelta()  # until it

    def load(self) -> None:
        """Read the file; a missing or damaged one means no photo change yet."""
        try:
            data = json.loads(self.path.read_text())
            self.changed = _read(data["changed"])
            self.held_until = _read(data.get("held_until"))
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            self.changed = self.held_until = None

    def save(self) -> None:
        data = {"changed": self.changed, "held_until": self.held_until}
        text = json.dumps({name: _written(moment) for name, moment in data.items()})
        try:
            write_text_atomic(self.path, f"{text}\n")
        except OSError as error:  # e.g. a read-only data folder: nothing breaks
            log.warning(f"Can't save the time of the photo change: {error}")

    def wait(self, now: datetime, delay: timedelta) -> None:
        """No scheduled photo change for ``delay`` from ``now``."""
        self.earliest, self.longest_wait = now + delay, delay

    def photo_changed(self, now: datetime) -> None:
        self.changed = now
        self.save()

    def hold(self, until: datetime) -> None:
        self.held_until = until
        self.save()

    def release(self, now: datetime) -> None:
        """End the hold (if there is one)."""
        if self.held(now):
            self.hold(now)

    def held(self, now: datetime) -> bool:
        return self.held_until is not None and now < self.held_until

    def forget(self) -> None:
        """The photo isn't on the display any more: the next start shows one."""
        self.changed = None
        self.save()

    def following(
        self, now: datetime, rhythm: Rhythm, schedule: WeeklySchedule
    ) -> datetime | None:
        """The next photo change in the ``rhythm`` after the last one; a time that
        is not after ``now`` means that it is due. ``None``: never."""
        self._check_clock(now)
        wanted = self._wanted(rhythm, self.changed) if self.changed else now
        if wanted is None:
            return None
        wanted = max(wanted, self.earliest or wanted)
        moment = max(wanted, now)
        return wanted if schedule.is_active(local(moment)) else rhythm.next(moment)

    def _wanted(self, rhythm: Rhythm, changed: datetime) -> datetime | None:
        """When the photo on the display has its time and is not on hold."""
        if self.held_until == FOREVER:
            return None
        photo = rhythm.after_photo(changed)
        hold = rhythm.after_hold(self.held_until) if self.held_until else photo
        return max(photo, hold) if photo and hold else None

    def _check_clock(self, now: datetime) -> None:
        """After the clock was set back: don't wait until it gets there again."""
        if self.changed and self.changed > now:
            self.changed = now
        if self.earliest and self.earliest > now + self.longest_wait:
            self.earliest = now


def _read(value: object) -> datetime | None:
    if value is None or value == RESUMED_BY_HAND:
        return FOREVER if value else None
    if not isinstance(value, int | float):
        raise TypeError(f"Not a time: {value}")
    return datetime.fromtimestamp(value).astimezone()


def _written(moment: datetime | None) -> float | str | None:
    if moment is None or moment == FOREVER:
        return RESUMED_BY_HAND if moment else None
    return moment.timestamp()
