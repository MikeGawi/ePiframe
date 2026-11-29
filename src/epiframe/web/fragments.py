"""Parts of the WebUI pages that htmx loads and refreshes (``/_...``)."""

from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Self

from flask import Flask, render_template, request

from epiframe.service.frame import Frame
from epiframe.web.api import login_required
from epiframe.web.context import context
from epiframe.web.status import read_status

HTMX_HEADER = "HX-Request"
NO_CHANGE = ("", HTTPStatus.NO_CONTENT)  # htmx keeps what is shown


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


def register(app: Flask) -> None:
    """Add the fragments to ``app``."""
    app.add_url_rule("/_status", view_func=status)
    app.add_url_rule("/_photos", view_func=photos)
