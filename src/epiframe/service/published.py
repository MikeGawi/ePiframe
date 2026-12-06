"""What the service tells other processes (``epiframe status``): the next
photo change, in a small file in RAM (``paths.STATUS_FILE``).

The folder is the systemd ``RuntimeDirectory`` of the service: it exists only
while the service runs. The service writes the file when it starts and after
every photo change, so a missing file means that the system service doesn't
run. A service that
doesn't run under systemd (``epiframe service`` in a terminal) has no folder and
writes nothing.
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


def publish(next_update: datetime | None, path: str | None = None) -> None:
    """Write the next photo change (nothing without the folder)."""
    target = Path(path or paths.STATUS_FILE)
    if not target.parent.is_dir():
        return
    value = next_update.timestamp() if next_update else None
    try:
        write_text_atomic(target, json.dumps({"next_update": value}) + "\n")
    except OSError as error:
        log.debug(f"Can't write {target}: {error}")


def read_published(path: str | None = None) -> Published | None:
    """What the running service wrote, ``None`` if it wrote nothing."""
    try:
        data = json.loads(Path(path or paths.STATUS_FILE).read_text())
        value = data["next_update"]
        when = None if value is None else datetime.fromtimestamp(value).astimezone()
        return Published(when)
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None
