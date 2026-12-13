"""What the service tells other processes (``epiframe status``): the next
photo change and whether the photo changes now, in a small file in RAM
(``paths.STATUS_FILE``).

The folder is the systemd ``RuntimeDirectory`` of the service: it exists only
while the service runs. The service writes the file when it starts, when a
photo change starts and after it, so a missing file means that the system
service doesn't run. A service that doesn't run under systemd (``epiframe
service`` in a terminal) has no folder and writes nothing.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from epiframe.config import paths
from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger

log = get_logger("service")


@dataclass(frozen=True)
class Published:
    next_update: datetime | None  # None: no photo change is planned
    busy: bool = False  # the photo changes now (the update and the display refresh)
    held: bool = False  # the photo is on hold


def publish(
    next_update: datetime | None,
    path: str | None = None,
    *,
    busy: bool = False,
    held: bool = False,
) -> None:
    """Write the next photo change, whether the photo changes now and whether it
    is on hold (nothing without the folder)."""
    target = Path(path or paths.STATUS_FILE)
    if not target.parent.is_dir():
        return
    value = next_update.timestamp() if next_update else None
    try:
        data = {"next_update": value, "busy": busy, "held": held}
        write_text_atomic(target, json.dumps(data) + "\n")
    except OSError as error:
        log.debug(f"Can't write {target}: {error}")


def read_published(path: str | None = None) -> Published | None:
    """What the running service wrote, ``None`` if it wrote nothing."""
    try:
        data = json.loads(Path(path or paths.STATUS_FILE).read_text())
        value = data["next_update"]
        when = None if value is None else datetime.fromtimestamp(value).astimezone()
        return Published(when, data.get("busy") is True, data.get("held") is True)
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None
