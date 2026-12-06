"""Unclean stops of the service: found at the next start, databases checked.

The service writes a marker file (with the boot id of the system) when it starts
and removes it when it stops cleanly. A marker found at the start means the last
run didn't stop cleanly:

- written in another boot: the system went down without stopping the service,
  i.e. a power cut or a hang (a clean shutdown or reboot stops the service);
- written in this boot: the service itself ended without its clean stop (a
  crash, killed, restarted by the systemd watchdog).

Then the service logs a warning, keeps it in a record file for the status bar of
the WebUI (:func:`last_unclean`, shown for :data:`SHOWN_FOR`) and checks its
SQLite databases (``PRAGMA quick_check``): a power cut may break one on an SD card
that acknowledges writes it hasn't done yet. A broken photo index or statistics
database is moved aside (``<name>.broken-<time>``) and created again by its next
use (the photos are indexed again, the statistics start over). The users database
is only reported: without it the WebUI and the API would be open to everybody.
"""

import enum
import json
import os
import sqlite3
import time
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from epiframe.config import paths
from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger

BOOT_ID_FILE = Path("/proc/sys/kernel/random/boot_id")
SHOWN_FOR = 7 * 24 * 3600  # seconds the status bar shows an unclean stop
DATABASE_FILES = ("-journal", "-wal", "-shm")  # next to an SQLite database
CORRUPT_CODES = (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)

SYSTEM_WARNING = (
    "ePiframe was not stopped cleanly: the system went down without a shutdown"
    " (a power cut or a hang)"
)
SERVICE_WARNING = (
    "ePiframe was not stopped cleanly: the service crashed or was killed"
    " (see journalctl -u ePiframe)"
)
BROKEN = "The database {} is broken, moved to {}: it is created again"
BROKEN_USERS = (
    "The users database {} is broken: restore it from a backup, or remove it and"
    " add the users again (epiframe users)"
)
CHECK_FAILED = "Can't check the database {}: {}"

log = get_logger("service")


class Reason(enum.StrEnum):
    """Why the last run didn't stop cleanly."""

    SYSTEM = "system"  # power cut or hang
    SERVICE = "service"  # crash or kill


STATUS_TEXTS = {Reason.SYSTEM: "Power cut or hang", Reason.SERVICE: "Service crash"}
WARNINGS = {Reason.SYSTEM: SYSTEM_WARNING, Reason.SERVICE: SERVICE_WARNING}


@dataclass(frozen=True)
class Unclean:
    """An unclean stop found at the start at ``time`` (Unix time)."""

    reason: Reason
    time: float

    def text(self) -> str:
        """For the status bar, e.g. ``Power cut or hang before 2026-12-04 15:14``."""
        moment = datetime.fromtimestamp(self.time).strftime("%Y-%m-%d %H:%M")
        return f"{STATUS_TEXTS[self.reason]} before {moment}"


def _time(now: float | None) -> float:
    return time.time() if now is None else now


def boot_id(path: Path = BOOT_ID_FILE) -> str:
    """The id of the current boot of the system (empty if it can't be read)."""
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def started(
    marker: str | os.PathLike[str] | None = None,
    record: str | os.PathLike[str] | None = None,
    now: float | None = None,
    boot: str | None = None,
) -> Unclean | None:
    """Mark the start of the service; return the unclean stop of the last run
    (also logged and recorded), ``None`` if it stopped cleanly."""
    marker_file = Path(marker or paths.SERVICE_MARKER_FILE)
    current = boot_id() if boot is None else boot
    unclean = _unclean(marker_file, current, _time(now))
    if unclean is not None:
        log.warning(WARNINGS[unclean.reason])
        _write(Path(record or paths.UNCLEAN_FILE), json.dumps(unclean.__dict__))
    _write(marker_file, current)
    return unclean


def _unclean(marker: Path, boot: str, now: float) -> Unclean | None:
    try:
        previous = marker.read_text().strip()
    except FileNotFoundError:
        return None
    except OSError:
        previous = ""
    same_boot = bool(boot) and previous == boot
    return Unclean(Reason.SERVICE if same_boot else Reason.SYSTEM, now)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, text)


def stopped(marker: str | os.PathLike[str] | None = None) -> None:
    """Mark the clean stop of the service."""
    Path(marker or paths.SERVICE_MARKER_FILE).unlink(missing_ok=True)


def last_unclean(
    record: str | os.PathLike[str] | None = None, now: float | None = None
) -> Unclean | None:
    """The unclean stop found within :data:`SHOWN_FOR`, if any."""
    try:
        data = json.loads(Path(record or paths.UNCLEAN_FILE).read_text())
        unclean = Unclean(Reason(data["reason"]), float(data["time"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    moment = _time(now)
    return unclean if 0 <= moment - unclean.time <= SHOWN_FOR else None


# ------------------------------------------------------------------ databases


def intact(path: Path) -> bool | None:
    """Whether the SQLite database ``path`` passes ``PRAGMA quick_check``
    (``True`` if there is none); ``None`` if it can't be opened (logged)."""
    if not path.exists():
        return True
    # read-write: a journal left by the power cut is rolled back first
    uri = f"{path.absolute().as_uri()}?mode=rw"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            rows = db.execute("PRAGMA quick_check").fetchall()
    except sqlite3.Error as error:
        if _corrupt(error):
            return False
        log.error(CHECK_FAILED.format(path, error))  # e.g. locked, no permission
        return None
    return rows == [("ok",)]


def _corrupt(error: sqlite3.Error) -> bool:
    """Whether ``error`` says the file is broken or not a database."""
    code = getattr(error, "sqlite_errorcode", 0) & 0xFF  # the primary result code
    return code in CORRUPT_CODES


def move_aside(path: Path, now: float | None = None) -> Path:
    """Rename the database ``path`` (and its journal files) to
    ``<name>.broken-<time>``; return the new name."""
    moment = datetime.fromtimestamp(_time(now))
    target = path.with_name(f"{path.name}.broken-{moment:%Y%m%d-%H%M%S}")
    for suffix in ("", *DATABASE_FILES):
        source = Path(f"{path}{suffix}")
        if source.exists():
            source.rename(f"{target}{suffix}")
    return target


def check_databases(
    rebuilt: Iterable[str | os.PathLike[str]],
    users: str | os.PathLike[str] | None = None,
    now: float | None = None,
) -> list[Path]:
    """Check the databases created again when missing (``rebuilt``: moved aside
    when broken) and the users database (only reported); return the moved ones."""
    moved = []
    for name in rebuilt:
        path = Path(name)
        if intact(path) is False:
            target = move_aside(path, now)
            log.warning(BROKEN.format(path, target))
            moved.append(target)
    users_path = Path(users or paths.USERS_DB_FILE)
    if intact(users_path) is False:
        log.error(BROKEN_USERS.format(users_path))
    return moved
