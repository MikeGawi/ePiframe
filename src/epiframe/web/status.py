"""The status of the frame (``/api/get_status``) with the 1.x texts."""

from dataclasses import dataclass, field
from datetime import timedelta

from epiframe.core import releases, system
from epiframe.core.releases import Release
from epiframe.service import unclean
from epiframe.service.frame import BUSY, Frame
from epiframe.update.sources import indexing_text
from epiframe.version import VERSION
from epiframe.web.api import doc

NOTHING = "-"
UPTIME_UNITS = (("week", 604800), ("day", 86400), ("hour", 3600), ("minute", 60))


def memory_text(memory: system.Memory | None) -> str:
    return f"{memory.ram.percent}%" if memory else NOTHING


def load_text(load: tuple[float, float, float] | None) -> str:
    return " ".join(f"{value:.2f}" for value in load) if load else NOTHING


def _counts(seconds: int) -> list[tuple[int, str]]:
    counts = []
    for unit, size in UPTIME_UNITS:
        count, seconds = divmod(seconds, size)
        counts.append((count, unit))
    return counts


def uptime_text(uptime: timedelta | None) -> str:
    """As ``uptime --pretty`` (1.x): ``up 1 week, 1 day, 14 hours, 52 minutes``."""
    if uptime is None:
        return NOTHING
    counts = _counts(int(uptime.total_seconds()))
    parts = [f"{count} {unit}{'s' * (count > 1)}" for count, unit in counts if count]
    return "up " + ", ".join(parts or ["0 minutes"])


def temperature_text(celsius: float | None, metric: bool) -> str:
    if celsius is None:
        return NOTHING
    if metric:
        return f"{celsius:.1f}\N{DEGREE SIGN}C"
    return f"{system.fahrenheit(celsius):.1f}\N{DEGREE SIGN}F"


def service_text(running: bool) -> str:
    return "Running" if running else "Not running!"


@dataclass(frozen=True)
class Status:
    """The status of the frame."""

    converted: float = field(
        metadata=doc("Modification time of the displayed photo (Unix time, 0: none)")
    )
    original: float = field(
        metadata=doc("Modification time of the original photo (Unix time, 0: none)")
    )
    load: str = field(metadata=doc("System load of 1, 5 and 15 minutes"))
    mem: str = field(metadata=doc("Used memory, e.g. 21%"))
    service: str = field(metadata=doc("ePiframe service: Running or Not running!"))
    state: str = field(
        metadata=doc("Idle or Busy (changing the photo, until the display shows it)")
    )
    temp: str = field(metadata=doc("CPU temperature in the configured units"))
    update: str = field(metadata=doc("When the photo changes next"))
    uptime: str = field(metadata=doc("Time since the system start"))
    version: str = field(metadata=doc("ePiframe version"))
    indexing: str = field(
        default="",
        metadata=doc(
            "Background photo indexing (a full scan of a big library), empty: none"
        ),
    )
    unclean: str = field(
        default="",
        metadata=doc(
            "The last unclean stop of the service in the last 7 days (a power cut,"
            " a hang or a crash), e.g. Power cut or hang before 2026-12-04 15:14;"
            " empty: none"
        ),
    )
    new_version: str = field(
        default="",
        metadata=doc(
            "A newer ePiframe release, e.g. v2.1.0 (checked once a day,"
            " check_new_version); empty: none"
        ),
    )
    new_version_url: str = field(
        default="",
        metadata=doc("The page of the newer release on GitHub; empty: none"),
    )


def new_version(frame: Frame) -> Release | None:
    """The newer release the service found (if it looks for them)."""
    if not frame.config.getint("check_new_version"):
        return None
    return releases.new_release()


def read_status(
    frame: Frame, next_update: str | None = None, *, busy: bool = False
) -> Status:
    """The status now (``-`` for what can't be read); ``next_update``: the text
    of the next photo change (default: the one of ``frame``); ``busy``: the photo
    changes, as another process (the service) knows (default: as ``frame`` knows)."""
    release = new_version(frame)
    return Status(
        converted=frame.modified("thumb_photo_convert_filename"),
        original=frame.modified("thumb_photo_download_name"),
        load=load_text(system.load_average()),
        mem=memory_text(system.memory()),
        service=service_text(system.service_running()),
        state=BUSY if busy else frame.state,
        temp=temperature_text(system.temperature(), frame.metric),
        update=frame.next_update_text() if next_update is None else next_update,
        uptime=uptime_text(system.uptime()),
        version=VERSION,
        indexing=indexing_text(frame.config.get("photo_db_file")),
        unclean=unclean_text(unclean.last_unclean()),
        new_version=release.tag if release else "",
        new_version_url=release.url if release else "",
    )


def unclean_text(last: unclean.Unclean | None) -> str:
    return last.text() if last else ""
