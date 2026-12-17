"""Refreshes the plugins with a schedule and puts the changed overlays on the photo.

:class:`OverlayRefresh` runs in its own thread of the service and looks every
:data:`CHECK` seconds:

- a plugin with a :meth:`~epiframe.plugins.base.Plugin.schedule` is refreshed
  once at the start, then at the times of its schedule (read again after every
  refresh; ``None`` or a wrong one: not refreshed until the service starts again);
- the weather stamp is due ``weather_refresh`` minutes after the last photo or
  overlays (each composition gets the weather);
- the changes wait until the overlays may be put on the photo
  (:attr:`~epiframe.service.frame.Trigger.OVERLAYS`): within the working hours,
  not during a photo change, on e-Paper ``overlay_interval`` minutes after the
  last refresh of the panel and not when the next photo change comes within
  :data:`SOON` (it shows the changes too). All changes go in one refresh.
  ``overlay_interval=0`` on e-Paper: never between the photo changes (the
  plugins are refreshed all the same, their data is ready for the next photo).
"""

import threading
from datetime import datetime, timedelta

from epiframe.core.logs import get_logger
from epiframe.core.sun import Place
from epiframe.plugins.base import Plugin
from epiframe.plugins.problems import ProblemStore
from epiframe.service.frame import Frame
from epiframe.update.pipeline import clean_file

CHECK = 30  # seconds between two looks
PHOTO = "photo_convert_filename"
MINUTE = 60  # seconds
SOON = timedelta(minutes=2)  # a photo change so near shows the changes itself

log = get_logger("service")


def _now() -> datetime:
    return datetime.now().astimezone()


class OverlayRefresh:
    """The overlays of ``frame``; :meth:`run` until ``stopping`` is set."""

    def __init__(self, frame: Frame, stopping: threading.Event) -> None:
        self.frame = frame
        self.stopping = stopping
        self._next: dict[str, datetime | None] = {}  # plugin folder: next refresh
        self._changed: float | None = None  # the first change that waits (epoch)
        self._asked = 0.0  # when the overlays were asked for last (epoch)

    def run(self) -> None:
        while not self.stopping.is_set():
            try:
                self.step()
            except Exception as error:  # e.g. the configuration got broken
                log.error(f"Error refreshing the overlays: {error}")
            self.stopping.wait(CHECK)

    def step(self, now: datetime | None = None) -> None:
        """Refresh what is due, put the changes on the photo if they may be."""
        now = now or _now()
        self.frame.refresh()
        if self._changes(now):
            self._mark(now)
        if self._waiting() and self._ready(now):
            self._changed = None
            self._asked = now.timestamp()
            self.frame.overlays()

    def _changes(self, now: datetime) -> bool:
        """Refresh the due plugins; return whether a picture changed."""
        plugins = self.frame.plugins.with_hook("refresh")
        changed = [self._due(one, now) and self._refresh(one, now) for one in plugins]
        # overlay_interval=0: refreshed all the same, shown by the next photo
        return (any(changed) or self._weather_due(now)) and not self._off()

    # ------------------------------------------------------------------ plugins

    def _due(self, plugin: Plugin, now: datetime) -> bool:
        if plugin.folder not in self._next:
            return True  # the start of the service
        following = self._next[plugin.folder]
        return following is not None and following <= now

    def _refresh(self, plugin: Plugin, now: datetime) -> bool:
        """Refresh ``plugin``; return whether its picture changed."""
        self._next[plugin.folder] = self._following(plugin, now)
        if self._next[plugin.folder] is None:
            return False
        try:
            changed = bool(plugin.refresh(self.frame))
        except Exception as error:
            log.error(f"Refresh of plugin {plugin.name} failed: {error!r}")
            ProblemStore().report(plugin, f"Refresh failed: {error!r}", by_core=True)
            return False
        ProblemStore().succeeded(plugin, by_core=True)
        if changed:
            log.info(f"Plugin {plugin.name}: the picture changed")
        return changed

    def _following(self, plugin: Plugin, now: datetime) -> datetime | None:
        """The refresh of ``plugin`` after this one, ``None``: never."""
        try:
            schedule = plugin.schedule()
            if schedule is None:
                return None
            schedule.check()
            return schedule.following(now, self._place())
        except Exception as error:
            log.error(f"Plugin {plugin.name} has a wrong schedule: {error}")
            return None

    def _place(self) -> Place | None:
        """The coordinates of the frame for the sun, if they are set."""
        config = self.frame.config
        try:
            return Place.from_strings(config.get("lat"), config.get("lon"))
        except ValueError:
            return None

    # ------------------------------------------------------------------ weather

    def _weather_due(self, now: datetime) -> bool:
        config = self.frame.config
        if not config.getint("show_weather"):
            return False
        minutes = config.getint("weather_refresh")
        return bool(minutes) and now.timestamp() - self._last() >= minutes * MINUTE

    # ---------------------------------------------------------------- the panel

    def _off(self) -> bool:
        """Whether the overlays wait for the photo changes (e-Paper,
        ``overlay_interval=0``)."""
        return self.frame.epaper and self._gap() == timedelta()

    def _mark(self, now: datetime) -> None:
        if self._changed is None:
            self._changed = now.timestamp()

    def _shown(self) -> float:
        """When the shown photo was made (epoch, 0: none)."""
        return self.frame.modified(PHOTO)

    def _last(self) -> float:
        """The last refresh of the panel, or the last one asked for."""
        return max(self._shown(), self._asked)

    def _waiting(self) -> bool:
        """Whether changes wait to be put on the photo."""
        if self._changed is not None and self._shown() > self._changed:
            self._changed = None  # a photo change has shown them
        return self._changed is not None

    def _ready(self, now: datetime) -> bool:
        """Whether the overlays may be put on the photo now."""
        return self._possible(now) and self._rested(now)

    def _possible(self, now: datetime) -> bool:
        frame = self.frame
        if not clean_file(frame.path(PHOTO)).is_file():
            self._changed = None  # nothing to put them on (calibration, convert=0)
            return False
        return frame.working(now) and not frame.busy

    def _rested(self, now: datetime) -> bool:
        """Whether the panel may be refreshed: the gap since the last refresh,
        and the next photo change not within :data:`SOON` (HDMI: not at all)."""
        gap = self._gap()
        following = self.frame.next_update
        rested = now.timestamp() - self._last() >= gap.total_seconds()
        return rested and (following is None or following - now > min(gap, SOON))

    def _gap(self) -> timedelta:
        """The shortest time between two refreshes of the panel."""
        if not self.frame.epaper:
            return timedelta()
        return timedelta(minutes=self.frame.config.getint("overlay_interval"))
