"""The update the frame starts itself (``epiframe-update.service``).

An admin of the WebUI, the Telegram bot, Home Assistant or the REST API starts
it with the ``update`` command (:mod:`epiframe.service.commands`). The service
user may only start the unit (a sudoers rule of the installers); the unit runs
``install.sh --update --yes`` as root, with its output in :data:`LOG_FILE`. The
update stops the service, so the frame remembers that it started one
(``paths.UPDATE_STARTED_FILE``): the service tells the result when the update
has ended (:func:`result`), also when it didn't install anything.
"""

import json
import time
from dataclasses import dataclass
from pathlib import Path

from epiframe.config import paths
from epiframe.core import system
from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger
from epiframe.version import VERSION

UNIT = "epiframe-update.service"
# install.sh writes it to /etc, the DEB package has it in /usr/lib
UNIT_FILES = (
    Path("/etc/systemd/system") / UNIT,
    Path("/usr/lib/systemd/system") / UNIT,
)
LOG_FILE = Path("/var/log/epiframe-update.log")
RUNNING = frozenset({"activating", "active", "reloading", "deactivating"})
LOG_LINES = 200

log = get_logger("service")


def installed(files: tuple[Path, ...] = UNIT_FILES) -> bool:
    """Whether the installation has the update unit (installed with 2.5 or newer)."""
    return any(path.is_file() for path in files)


def running() -> bool:
    return system.systemd_property("ActiveState", UNIT) in RUNNING


def start() -> bool:
    """Start the update; whether systemd took it (failures are logged)."""
    return system.run(
        system.privileged([system.SYSTEMCTL, "--no-block", "start", UNIT])
    )


def log_tail(path: Path = LOG_FILE, lines: int = LOG_LINES) -> str:
    """The end of the output of the last update (empty when there is none)."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


@dataclass(frozen=True)
class Started:
    """An update started from this version to ``tag``."""

    version: str
    tag: str
    time: float


def mark_started(tag: str) -> None:
    started = Started(VERSION, tag, time.time())
    write_text_atomic(paths.UPDATE_STARTED_FILE, json.dumps(started.__dict__) + "\n")


def started() -> Started | None:
    try:
        data = json.loads(Path(paths.UPDATE_STARTED_FILE).read_text())
        return Started(str(data["version"]), str(data["tag"]), float(data["time"]))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        return Started("?", "?", 0.0)  # damaged: told as ended, then removed


def clear_started() -> None:
    Path(paths.UPDATE_STARTED_FILE).unlink(missing_ok=True)


def in_progress() -> bool:
    """An update started by the frame hasn't been told about yet."""
    return Path(paths.UPDATE_STARTED_FILE).exists()


@dataclass(frozen=True)
class Result:
    updated: bool  # a new version runs
    text: str


def result() -> Result | None:
    """The result of the update the frame started, once it has ended (the mark is
    removed); ``None`` while it runs or without one."""
    found = started()
    if found is None or running():
        return None
    clear_started()
    if found.version != VERSION:
        return Result(True, f"ePiframe was updated from {found.version} to {VERSION}")
    return Result(
        False,
        f"the update to {found.tag} didn't install it, {VERSION} runs"
        f" (log: {LOG_FILE})",
    )
