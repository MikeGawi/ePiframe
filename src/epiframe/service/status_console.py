"""``epiframe status``: the status bar of the WebUI in the console.

The state and the next photo change come from the running service
(:mod:`epiframe.service.published`; the state also from the PID file of an
update started in a terminal), the newer release from its daily check
(:mod:`epiframe.core.releases`).
"""

from dataclasses import fields
from datetime import datetime

from epiframe.config import paths
from epiframe.core.console import Say
from epiframe.core.releases import Release, update_hint
from epiframe.service.frame import Frame, next_update_text
from epiframe.service.published import read_published
from epiframe.web.status import Status, read_status

UNKNOWN = "unknown (the service doesn't run as a system service)"
# the shown fields and their labels, in the order of the WebUI status bar
LABELS = {
    "state": "State",
    "service": "Service",
    "update": "Next update",
    "indexing": "Indexing",
    "unclean": "Last stop",
    "load": "Load",
    "mem": "Memory usage",
    "uptime": "Uptime",
    "temp": "Temperature",
}
OPTIONAL = frozenset({"indexing", "unclean"})  # shown when set
WIDTH = max(map(len, LABELS.values())) + 2


def published_update(now: datetime | None = None) -> str:
    """The next photo change the service published, :data:`UNKNOWN` without."""
    published = read_published()
    if published is None:
        return UNKNOWN
    now = now or datetime.now().astimezone()
    return next_update_text(published.next_update, now, held=published.held)


def status_lines(status: Status) -> list[str]:
    return [f"ePiframe {status.version}", *_fields(status), *_update(status)]


def _fields(status: Status) -> list[str]:
    values = {item.name: str(getattr(status, item.name)) for item in fields(status)}
    return [
        _line(label, values[name])
        for name, label in LABELS.items()
        if values[name] or name not in OPTIONAL
    ]


def _update(status: Status) -> list[str]:
    if not status.new_version:
        return []
    release = Release(status.new_version, status.new_version_url)
    return [
        _line("Update", f"{release.tag} available"),
        " " * (WIDTH + 2) + f"-> {update_hint(release)}",
    ]


def _line(label: str, value: str) -> str:
    # the next update has two lines in the WebUI
    return f"  {label + ':':<{WIDTH}}{value.replace(chr(10), ', ')}"


class StatusConsole:
    def __init__(self, say: Say = print) -> None:
        self.say = say

    def run(self) -> int:
        frame = Frame(
            lambda trigger: None, paths.CONFIG_FILE, plugins_dir=paths.PLUGINS_DIR
        )
        published = read_published()
        busy = published is not None and published.busy
        for line in status_lines(read_status(frame, published_update(), busy=busy)):
            self.say(line)
        return 0
