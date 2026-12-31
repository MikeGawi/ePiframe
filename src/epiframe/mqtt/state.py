"""The state message of the frame: the values of the sensors and the switches,
also of the sensors of plugins."""

import sqlite3
import time
from collections.abc import Sequence
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

from epiframe.config import paths
from epiframe.core import system, updater, wifi
from epiframe.core.releases import new_release
from epiframe.display.controller import StateFile
from epiframe.mqtt.entities import (
    DISPLAY,
    HOLD,
    INTERVAL,
    OFF,
    ON,
    SITE,
    is_hdmi,
    photo_format,
)
from epiframe.mqtt.plugins import PluginSensor, PluginSensors
from epiframe.photos.index import PhotoIndex
from epiframe.service.frame import Frame
from epiframe.service.health import Health, HealthSource
from epiframe.version import VERSION

PHOTO = "photo_convert_filename"
SLOW_EVERY = 60  # seconds between two readings of the system and the display
JPEG_QUALITY = 85

State = dict[str, Any]


def _time(moment: datetime | None) -> str | None:
    return moment.astimezone().isoformat(timespec="seconds") if moment else None


def photo_count(path: Path) -> int | None:
    """The photos in the index at ``path`` (``None``: no index yet, or busy)."""
    if not path.is_file():
        return None
    try:
        with PhotoIndex(path) as index:
            return index.count()
    except sqlite3.Error:
        return None


def _switch_state(value: bool | None) -> str | None:
    return None if value is None else ON if value else OFF


def wifi_signal() -> int | None:
    """The signal of the first connected Wi-Fi interface, dBm."""
    return next(filter(None, map(wifi.signal_level, wifi.interfaces())), None)


class FrameState:
    """Reads the state: what the photo change changes always, the rest (it would
    change the message all the time, and costs more) every
    :data:`SLOW_EVERY` seconds (a new sensor of a plugin: at once)."""

    def __init__(self, frame: Frame, health: HealthSource = Health) -> None:
        self.frame = frame
        self.health = health
        self.plugin_sensors = PluginSensors(frame.plugins)
        self._slow: State = {}
        self._read_at: float | None = None

    def forget(self) -> None:
        """Read everything the next time (e.g. the display was switched)."""
        self._read_at = None

    def read(self, plugin_sensors: Sequence[PluginSensor] = ()) -> State:
        """The state with the values of ``plugin_sensors``."""
        changed = self.frame.modified(PHOTO)
        health = self.health()
        if self._due(plugin_sensors):
            self._slow = self._read_slow(plugin_sensors)
            self._read_at = time.monotonic()
        return {
            "state": self.frame.state,
            "next_update": _time(self.frame.next_update),
            HOLD: ON if self.frame.held else OFF,
            "internet": _switch_state(health.online),
            "problem": ON if health.problems else OFF,
            "problems": health.problems,
            "photo_changed": _time(datetime.fromtimestamp(changed))
            if changed
            else None,
            **self._slow,
        }

    def _due(self, plugin_sensors: Sequence[PluginSensor]) -> bool:
        if self._read_at is None or time.monotonic() - self._read_at >= SLOW_EVERY:
            return True
        return any(sensor.key not in self._slow for sensor in plugin_sensors)

    def _read_slow(self, plugin_sensors: Sequence[PluginSensor]) -> State:
        memory = system.memory()
        celsius = system.temperature()
        load = system.load_average()
        config = self.frame.config
        return {
            "load": None if load is None else round(load[0], 2),
            "wifi_signal": wifi_signal(),
            "update": self._update(),
            "photos": photo_count(Path(config.get("photo_db_file"))),
            "temperature": None if celsius is None else round(celsius, 1),
            "memory": memory.ram.percent if memory else None,
            INTERVAL: round(self.frame.slide_interval / 60),
            **self._display(),
            **self.plugin_sensors.values(plugin_sensors),
        }

    def _update(self) -> State:
        """The update entity: the newest release found by the daily check."""
        release = (
            new_release() if self.frame.config.getint("check_new_version") else None
        )
        installed = VERSION.removeprefix("v")
        return {
            "installed_version": installed,
            "latest_version": release.tag.removeprefix("v") if release else installed,
            "title": "ePiframe",
            "release_url": release.url if release else f"{SITE}/releases",
            # an update started by the frame runs (the service stops meanwhile)
            "in_progress": updater.in_progress(),
        }

    def _display(self) -> State:
        if not is_hdmi(self.frame.config):
            panel = StateFile(paths.DISPLAY_STATE_FILE).read()
            return {
                "full_refreshes": panel.full_total,
                "partial_refreshes": panel.partial_total,
            }
        on = self.frame.hdmi.state()
        return {DISPLAY: None if on is None else ON if on else OFF}


def photo_message(frame: Frame) -> bytes:
    """The displayed photo as an image a browser shows."""
    output = BytesIO()
    with Image.open(frame.path(PHOTO)) as photo:
        if photo_format(frame.config) == "JPEG":
            photo.convert("RGB").save(output, "JPEG", quality=JPEG_QUALITY)
        else:
            photo.save(output, "PNG")
    return output.getvalue()
