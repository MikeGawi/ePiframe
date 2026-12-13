"""The state message of the frame: the values of the sensors and the switch."""

import sqlite3
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

from epiframe.config import paths
from epiframe.core import system
from epiframe.display.controller import StateFile
from epiframe.mqtt.entities import (
    DISPLAY,
    HOLD,
    INTERVAL,
    OFF,
    ON,
    is_hdmi,
    photo_format,
)
from epiframe.photos.index import PhotoIndex
from epiframe.service.frame import Frame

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


class FrameState:
    """Reads the state: what the photo change changes always, the rest (it would
    change the message all the time, and costs more) every
    :data:`SLOW_EVERY` seconds."""

    def __init__(self, frame: Frame) -> None:
        self.frame = frame
        self._slow: State = {}
        self._read_at: float | None = None

    def forget(self) -> None:
        """Read everything the next time (e.g. the display was switched)."""
        self._read_at = None

    def read(self) -> State:
        changed = self.frame.modified(PHOTO)
        if self._due():
            self._slow = self._read_slow()
            self._read_at = time.monotonic()
        return {
            "state": self.frame.state,
            "next_update": _time(self.frame.next_update),
            HOLD: ON if self.frame.held else OFF,
            "photo_changed": _time(datetime.fromtimestamp(changed))
            if changed
            else None,
            **self._slow,
        }

    def _due(self) -> bool:
        return self._read_at is None or time.monotonic() - self._read_at >= SLOW_EVERY

    def _read_slow(self) -> State:
        memory = system.memory()
        celsius = system.temperature()
        config = self.frame.config
        return {
            "photos": photo_count(Path(config.get("photo_db_file"))),
            "temperature": None if celsius is None else round(celsius, 1),
            "memory": memory.ram.percent if memory else None,
            INTERVAL: round(self.frame.slide_interval / 60),
            **self._display(),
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
