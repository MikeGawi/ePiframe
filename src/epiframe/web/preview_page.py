"""*Plugins → Preview*: the photo with the plugins, the tiles and the stamps as
other displays would show it (:mod:`epiframe.update.preview`).

The page lists the chosen displays with the tiles left out on each; every image
is a request of its own (``preview_image``), so the page is there at once and the
conversions (one at a time) fill it in.
"""

from typing import Any

from flask import Flask, Response, render_template, request

from epiframe.core.logs import get_logger
from epiframe.photos.info import PhotoInfo
from epiframe.service.frame import Frame
from epiframe.tiles.preview import SAMPLE_INFO
from epiframe.update import UpdateError
from epiframe.update.preview import (
    DEFAULT_KEYS,
    Target,
    find,
    frame_photo,
    preview_pipeline,
    preview_png,
    targets,
)
from epiframe.web.api import level_required
from epiframe.web.context import context
from epiframe.web.extensions import Level

SAMPLE = "sample"  # the photo parameter: the sample photo

log = get_logger("web")


class Chosen:
    """The choices of the query: the displays, the one plugin, the photo."""

    def __init__(self, frame: Frame) -> None:
        self.keys = request.args.getlist("display") or list(DEFAULT_KEYS)
        folders = {plugin.folder for plugin in frame.plugins.enabled()}
        plugin = request.args.get("plugin", "")
        self.plugin = plugin if plugin in folders else ""
        self.original, self.info = frame_photo(frame.config)
        wanted = request.args.get("photo") != SAMPLE
        self.photo = self.original if wanted else None

    @property
    def sample(self) -> bool:
        return self.photo is None

    @property
    def only(self) -> str | None:
        """The folder of the one plugin shown (``None``: all)."""
        return self.plugin or None

    @property
    def shown_info(self) -> PhotoInfo | None:
        """The info of the photo shown: of the frame's photo, or the sample's."""
        return SAMPLE_INFO if self.sample else self.info


def _left_out(frame: Frame, chosen: Chosen) -> list[tuple[Target, list[str]]]:
    """The chosen displays with the tiles left out on each."""
    return [
        (
            target,
            preview_pipeline(frame.config, frame.plugins, target, chosen.only).problems(
                chosen.shown_info
            ),
        )
        for target in find(chosen.keys)
    ]


@level_required(Level.ADMIN)
def preview_page() -> Any:
    frame = context().frame
    frame.refresh()
    chosen = Chosen(frame)
    return render_template(
        "preview.html",
        plugins=frame.plugins.plugins,
        not_loaded=frame.plugins.not_loaded,
        enabled=frame.plugins.enabled(),
        usual=find(list(DEFAULT_KEYS)),
        others=[one for one in targets() if one.key not in DEFAULT_KEYS],
        chosen=chosen,
        shown=_left_out(frame, chosen),
        sample=SAMPLE,
    )


@level_required(Level.ADMIN)
def preview_image() -> Any:
    frame = context().frame
    chosen = Chosen(frame)
    found = find([request.args.get("display", "")])
    if not found:
        return Response("Unknown display", 404, mimetype="text/plain")
    pipeline = preview_pipeline(frame.config, frame.plugins, found[0], chosen.only)
    try:
        png = preview_png(pipeline, chosen.photo, chosen.info)
    except UpdateError as error:
        log.error(f"Preview of {found[0].label} failed: {error}")
        return Response(str(error), 500, mimetype="text/plain")
    return Response(png, mimetype="image/png", headers={"Cache-Control": "no-store"})


def register(app: Flask) -> None:
    app.add_url_rule("/plugins/preview", view_func=preview_page)
    app.add_url_rule("/plugins/preview/image", view_func=preview_image)
