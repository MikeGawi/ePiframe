"""The daily summary (``notify_digest``: its time)."""

from collections.abc import Sequence
from datetime import datetime

from epiframe.core.schedule import parse_clock
from epiframe.notify.memory import Memory
from epiframe.service.frame import Frame
from epiframe.service.welcome import photo_count

NEXT_FORMAT = "%d.%m %H:%M"


def digest_due(setting: str, last: str, now: datetime) -> bool:
    """Whether the time of ``setting`` (empty: never) has come and today's
    summary isn't made yet (``last``: the day of the last one)."""
    if not setting.strip() or last == now.date().isoformat():
        return False
    return now.time() >= parse_clock(setting)


def photos_text(count: int) -> str:
    return f"{count} photo{'s' * (count != 1)}"


def library_text(count: int, before: int | None) -> str:
    """``5230 photos in the library (+3)``."""
    change = 0 if before is None else count - before
    return f"{photos_text(count)} in the library" + (
        f" ({change:+d})" if change else ""
    )


def digest_text(
    frame: Frame,
    memory: Memory,
    *,
    problems: Sequence[str],
    space: str,
    celsius: float | None,
) -> tuple[str, int]:
    """The summary and the number of photos in the library."""
    following = frame.next_update
    library = photo_count(frame)
    parts = [
        f"{photos_text(memory.photos)} shown",
        following.strftime(f"the next photo {NEXT_FORMAT}") if following else "",
        library_text(library, memory.library),
        space,
        "" if celsius is None else frame.temperature_text(celsius),
        f"problems: {', '.join(problems)}" if problems else "no problems",
    ]
    return "daily summary: " + "; ".join(filter(None, parts)), library
