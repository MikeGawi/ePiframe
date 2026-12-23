"""What the service looks at every minute for the notifications that are turned on
(``[Notifications]``): the internet connection, the disk, the temperature, a new
ePiframe release and the time of the daily summary.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from epiframe.config.property import ValueSource
from epiframe.core import system
from epiframe.core.releases import Release, new_release
from epiframe.core.system import Usage
from epiframe.notify.digest import digest_due, digest_text
from epiframe.notify.memory import Memory
from epiframe.notify.notifier import Kind, Notifier
from epiframe.service.frame import Frame

GIBIBYTE = 1024**3
DISK_LOW = 1 * GIBIBYTE  # free: below both is almost full
DISK_LOW_SHARE = 0.1
DISK_ENOUGH = 1.2  # times as much: has space again (no flapping at the limit)
HOT = 80.0  # degrees Celsius: the Raspberry Pi slows down
HOT_FOR = 10 * 60  # seconds
COOL = 75.0  # fine again below
OFFLINE_FOR = 10 * 60  # seconds: shorter outages aren't worth a message
TIME_FORMAT = "%H:%M"
DAY_TIME_FORMAT = "%d.%m %H:%M"


@dataclass
class Readings:
    """What is read of the system (replaceable in tests)."""

    disk: Callable[[Path], Usage | None] = system.disk_usage
    temperature: Callable[[], float | None] = system.temperature
    release: Callable[[], Release | None] = new_release
    monotonic: Callable[[], float] = time.monotonic
    now: Callable[[], datetime] = datetime.now


def disk_folder(config: ValueSource) -> Path:
    """Where the frame writes: the folder of its databases."""
    return Path(config.get("photo_db_file")).absolute().parent


def disk_low(usage: Usage, margin: float = 1.0) -> bool:
    free = usage.total - usage.used
    limits = (DISK_LOW, usage.total * DISK_LOW_SHARE)
    return all(free < limit * margin for limit in limits)


def space_text(usage: Usage) -> str:
    free = (usage.total - usage.used) / GIBIBYTE
    return f"{free:.1f} GiB free of {usage.total / GIBIBYTE:.1f} GiB"


def outage_text(start: datetime, end: datetime) -> str:
    """``the internet connection is back: offline 14:02-14:40 (38 minutes)``."""
    same_day = start.date() == end.date()
    since = start.strftime(TIME_FORMAT if same_day else DAY_TIME_FORMAT)
    until = end.strftime(TIME_FORMAT if same_day else DAY_TIME_FORMAT)
    minutes = round((end - start).total_seconds() / 60)
    return (
        f"the internet connection is back: offline {since}-{until} ({minutes} minutes)"
    )


class Conditions:
    def __init__(
        self, frame: Frame, notifier: Notifier, readings: Readings | None = None
    ) -> None:
        self.frame = frame
        self.notifier = notifier
        self.readings = readings or Readings()
        self.memory = Memory.load()
        self.raised: set[Kind] = set()
        self.offline_since: float | None = None  # monotonic
        self.hot_since: float | None = None  # monotonic

    def _on(self, setting: str) -> bool:
        return bool(self.frame.config.getint(setting))

    def check(self, online: bool) -> None:
        """Once a minute, with the result of the internet connection check."""
        self.check_connection(online)
        self._follow(Kind.DISK, "notify_disk", self.disk)
        self._follow(Kind.HEAT, "notify_temperature", self.heat)
        self.check_release()
        if online:  # the clock is right then, also without a battery
            self.check_digest()

    # ------------------------------------------------------------- connection

    def check_connection(self, online: bool) -> None:
        now = self.readings.monotonic()
        since = now if self.offline_since is None else self.offline_since
        self.offline_since = None if online else since
        if online and now - since >= OFFLINE_FOR:
            self._outage(now - since)

    def _outage(self, seconds: float) -> None:
        if not self._on("notify_offline"):
            return
        end = self.readings.now()  # the clock may have been wrong at the start
        text = outage_text(end - timedelta(seconds=seconds), end)
        self.notifier.event("offline", text, detail=f"{round(seconds / 60)}")

    # --------------------------------------------------------------- incidents

    def _follow(
        self, kind: Kind, setting: str, find: Callable[[bool], str | None]
    ) -> None:
        """Start or end the incident of ``kind``. ``find`` (whether it goes on
        already) gives its reason, empty: all is fine, ``None``: unknown."""
        if not self._on(setting):
            self._leave(kind)
            return
        raised = kind in self.raised
        reason = find(raised)
        if reason is not None and bool(reason) is not raised:
            self._change(kind, reason)

    def _change(self, kind: Kind, reason: str) -> None:
        if reason:
            self.raised.add(kind)
            self.notifier.problem(kind, reason)
        else:
            self.raised.remove(kind)
            self.notifier.resolved(kind)

    def _leave(self, kind: Kind) -> None:
        if kind in self.raised:
            self.raised.remove(kind)
            self.notifier.drop(kind)

    def disk(self, raised: bool) -> str | None:
        usage = self.readings.disk(disk_folder(self.frame.config))
        if usage is None:
            return None
        low = disk_low(usage, DISK_ENOUGH if raised else 1.0)
        return space_text(usage) if low else ""

    def heat(self, raised: bool) -> str | None:
        celsius = self.readings.temperature()
        if celsius is None:
            return None
        text = self.frame.temperature_text(celsius)
        if raised:
            return text if celsius >= COOL else ""
        return text if self._hot_long(celsius) else ""

    def _hot_long(self, celsius: float) -> bool:
        if celsius < HOT:
            self.hot_since = None
            return False
        now = self.readings.monotonic()
        self.hot_since = now if self.hot_since is None else self.hot_since
        return now - self.hot_since >= HOT_FOR

    # ------------------------------------------------------------ once a day

    def check_release(self) -> None:
        """A new release found by the daily check (``check_new_version``), once."""
        if not self._on("notify_version"):
            return
        release = self.readings.release()
        if release is None or release.tag == self.memory.version:
            return
        self.memory.version = release.tag
        self.memory.save()
        text = f"ePiframe {release.tag} is available: {release.url}"
        self.notifier.event("new_version", text, detail=release.tag)

    def photo_shown(self) -> None:
        """Count the photo for the daily summary."""
        if self.frame.config.get("notify_digest"):
            self.memory.photos += 1
            self.memory.save()

    def check_digest(self) -> None:
        now = self.readings.now()
        setting = self.frame.config.get("notify_digest")
        if not digest_due(setting, self.memory.digest, now):
            return
        usage = self.readings.disk(disk_folder(self.frame.config))
        text, library = digest_text(
            self.frame,
            self.memory,
            problems=list(self.notifier.problems()),
            space=space_text(usage) if usage else "",
            celsius=self.readings.temperature(),
        )
        self.memory.digest = now.date().isoformat()
        self.memory.photos, self.memory.library = 0, library
        self.memory.save()
        self.notifier.event("daily_summary", text)
