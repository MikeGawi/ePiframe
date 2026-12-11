"""When the photo changes next.

:class:`Timetable` keeps the time of the last photo change in a small file on the
SD card (``paths.SCHEDULE_FILE``, written once per change), so a restart of the
service or a power cut goes on with the photo on the display instead of changing
it. The next change follows from that time, the settings and the working hours;
it is a time of the clock, not a countdown: when a Raspberry Pi (without a battery
clock) gets the right time from the internet after the start, an overdue change is
noticed within a minute.
"""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger
from epiframe.core.schedule import WeeklySchedule

log = get_logger("service")


def local(moment: datetime) -> datetime:
    """``moment`` as a naive local time (what :class:`WeeklySchedule` uses)."""
    return moment.astimezone().replace(tzinfo=None)


class Timetable:
    """The last photo change (aware times), kept in the file ``path``."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self.changed: datetime | None = None  # None: change the photo now
        # no scheduled change before it (the start of the service, a failed change)
        self.earliest: datetime | None = None

    def load(self) -> None:
        """Read the file; a missing or damaged one means no photo change yet."""
        try:
            changed = json.loads(self.path.read_text())["changed"]
            self.changed = datetime.fromtimestamp(changed).astimezone()
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            self.changed = None

    def save(self) -> None:
        changed = self.changed.timestamp() if self.changed else None
        try:
            write_text_atomic(self.path, json.dumps({"changed": changed}) + "\n")
        except OSError as error:  # e.g. a read-only data folder: nothing breaks
            log.warning(f"Can't save the time of the photo change: {error}")

    def photo_changed(self, now: datetime) -> None:
        self.changed = now
        self.save()

    def forget(self) -> None:
        """The photo isn't on the display any more: the next start shows one."""
        self.changed = None
        self.save()

    def following(
        self, now: datetime, interval: timedelta, schedule: WeeklySchedule
    ) -> datetime | None:
        """The next photo change, ``interval`` after the last one; a time that is
        not after ``now`` means that it is due. ``None``: no working hours."""
        self._check_clock(now, interval)
        wanted = self.changed + interval if self.changed else now
        wanted = max(wanted, self.earliest or wanted)
        moment = local(max(wanted, now))
        if schedule.is_active(moment):
            return wanted
        try:
            return schedule.next_start(moment)
        except ValueError:
            return None

    def _check_clock(self, now: datetime, interval: timedelta) -> None:
        """After the clock was set back: don't wait until it gets there again."""
        if self.changed and self.changed > now:
            self.changed = now
        if self.earliest and self.earliest > now + interval:
            self.earliest = now
