"""Parts of the WebUI pages that htmx loads and refreshes (``/_...``)."""

from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any, Self

from flask import Flask, render_template, request

from epiframe.diagnostics.doctor import checked_at, grouped, summary
from epiframe.service.frame import Frame
from epiframe.web.api import level_required, login_required
from epiframe.web.context import context
from epiframe.web.endpoints import diagnose
from epiframe.web.extensions import Level
from epiframe.web.status import read_status

HTMX_HEADER = "HX-Request"
NO_CHANGE = ("", HTTPStatus.NO_CONTENT)  # htmx keeps what is shown
LOG_TAIL = 256 * 1024  # bytes of the log a page starts with


def htmx_request() -> bool:
    return request.headers.get(HTMX_HEADER) == "true"


@dataclass(frozen=True)
class Photos:
    """Modification times of the photos (``0``: none); they are also the
    versions in the photo URLs, so the browser downloads a changed photo only."""

    original: float
    converted: float

    @classmethod
    def of(cls, frame: Frame) -> Self:
        return cls(
            frame.modified("thumb_photo_download_name"),
            frame.modified("thumb_photo_convert_filename"),
        )

    @classmethod
    def shown(cls) -> Self | None:
        """The versions the page shows (query parameters), if it sent them."""
        try:
            return cls(
                float(request.args["original"]), float(request.args["converted"])
            )
        except (KeyError, ValueError):
            return None


@dataclass(frozen=True)
class LogPart:
    """Complete lines of the log: ``text`` from byte ``start`` to ``end``."""

    text: str
    start: int
    end: int  # where the next part starts
    whole: bool  # the page shows this text only (a start or a new log file)


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:  # no log yet
        return 0


def _read(path: Path, start: int, end: int) -> bytes:
    try:
        with path.open("rb") as file:
            file.seek(start)
            return file.read(end - start)
    except OSError:
        return b""


def _lines(data: bytes, start: int, whole: bool) -> tuple[bytes, int]:
    """The complete lines of ``data`` (read from byte ``start``) and their start."""
    if whole and start > 0:  # the tail begins in the middle of a line
        skipped = data.find(b"\n") + 1
        data, start = data[skipped:], start + skipped
    return data[: data.rfind(b"\n") + 1], start  # the last one may be being written


def read_log(path: Path, shown: int | None, tail: int = LOG_TAIL) -> LogPart | None:
    """The lines after byte ``shown`` (``None``: nothing shown yet), or the last
    ``tail`` bytes when nothing is shown or the file is shorter (a new day's
    log). Only complete lines; ``None`` when there is nothing new."""
    size = _size(path)
    if shown is None or shown > size:
        start, whole = max(0, size - tail), True
    else:
        start, whole = shown, False
    data, start = _lines(_read(path, start, size), start, whole)
    if not whole and not data:
        return None
    return LogPart(data.decode(errors="replace"), start, start + len(data), whole)


def _shown() -> int | None:
    try:
        return int(request.args["shown"])
    except (KeyError, ValueError):
        return None


@level_required(Level.ADMIN)
def log() -> Any:
    """New lines of the log page (``204`` when there are none)."""
    path = Path(context().frame.config.get("log_files"))
    part = read_log(path, _shown())
    if part is None:
        return NO_CHANGE
    return render_template("_log.html", part=part)


@login_required
def status() -> Any:
    return render_template("_status.html", status=read_status(context().frame))


@login_required
def photos() -> Any:
    """The photos of the home page; no content while the shown ones are current."""
    current = Photos.of(context().frame)
    if Photos.shown() == current:
        return NO_CHANGE
    return render_template("_photos.html", photos=current)


@level_required(Level.ADMIN)
def diagnostics() -> Any:
    """The results of the diagnostics page (the checks run now)."""
    report = diagnose(context().frame)
    return render_template(
        "_diagnostics.html",
        report=report,
        groups=grouped(report.results),
        summary=summary(report),
        checked=checked_at(report),
    )


def register(app: Flask) -> None:
    """Add the fragments to ``app``."""
    app.add_url_rule("/_status", view_func=status)
    app.add_url_rule("/_photos", view_func=photos)
    app.add_url_rule("/_log", view_func=log)
    app.add_url_rule("/_diagnostics", view_func=diagnostics)
