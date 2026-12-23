"""The Tiles page of the WebUI (a tab of Plugins): where each tile source has its
tile, with a preview of the real tiles on the current photo.

*Preview* draws the values of the form without saving them; *Save* checks them
(declared sizes, inside the grid, no two tiles on one cell), writes ``tiles.cfg``
and puts them on the photo: the overlays again, or a new conversion when a strip
changed (the photo is fitted into the rest). Saved entries of sources that are
not offered now (a plugin turned off) are kept.
"""

import base64
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from flask import Flask, flash, redirect, render_template, request, url_for

from epiframe.core.audit import audit
from epiframe.photos.info import PhotoInfo, info_file
from epiframe.photos.stamp import TILE_KEY as INFO_KEY
from epiframe.service.frame import Frame
from epiframe.tiles.compose import FrameTiles, TileSource
from epiframe.tiles.layout import LAYOUT_FILE, read_layout, write_layout
from epiframe.tiles.model import Edge, Placement, TileSize
from epiframe.tiles.preview import SAMPLE_INFO, SAMPLE_WEATHER, preview_png
from epiframe.tiles.sources import tile_sources
from epiframe.tiles.theme import ThemeName
from epiframe.update.pipeline import clean_file
from epiframe.weather.tile import TILE_KEY
from epiframe.web.actor import who
from epiframe.web.api import level_required
from epiframe.web.context import context
from epiframe.web.csrf import check_csrf
from epiframe.web.extensions import Level
from epiframe.web.forms import ACTION

SAVE = "save"
PHOTO = "photo_convert_filename"


@dataclass(frozen=True)
class Row:
    """A tile source on the page with its current placement (``None``: no tile)."""

    source: TileSource
    placement: Placement | None


def placements_from(
    sources: list[TileSource], form: Mapping[str, str]
) -> tuple[list[Placement], list[str]]:
    """The placements of the form (columns and rows from 1) and its wrong values."""
    placements, wrong = [], []
    for source in sources:
        key = source.key
        size = form.get(f"size-{key}", "")
        if not size:
            continue
        try:
            placements.append(
                Placement(
                    key,
                    TileSize(size),
                    int(form.get(f"column-{key}", "1")) - 1,
                    int(form.get(f"row-{key}", "1")) - 1,
                    Edge(form.get(f"edge-{key}", Edge.LEFT)),
                    _theme(form.get(f"theme-{key}", "")),
                )
            )
        except ValueError:
            wrong.append(f"{source.name}: wrong values")
    return placements, wrong


def _theme(value: str) -> ThemeName | None:
    return ThemeName(value) if value else None


def _strips(placements: list[Placement]) -> set[tuple[str, Edge]]:
    """The strips (their edges take a part of the photo; not their themes)."""
    strips = (one for one in placements if one.size is TileSize.STRIP)
    return {(strip.source, strip.edge) for strip in strips}


def _save(
    frame: Frame, offered: set[str], saved: list[Placement], new: list[Placement]
) -> None:
    folder = frame.plugins.directory
    kept = [placement for placement in saved if placement.source not in offered]
    write_layout(folder / LAYOUT_FILE, new + kept)
    audit(who(), "tiles saved")
    if _strips(saved) != _strips(new):
        frame.redisplay()  # the photo is fitted again
        flash("Saved. The frame converts the photo again for the strip.", "success")
    else:
        frame.overlays()
        flash("Saved. The frame shows the tiles after its refresh.", "success")


@level_required(Level.ADMIN)
def tiles_page() -> Any:
    frame = context().frame
    frame.refresh()
    sources = tile_sources(
        frame.config, frame.plugins, SAMPLE_WEATHER, _info_lines(frame)
    )
    saved = read_layout(frame.plugins.directory / LAYOUT_FILE)
    if request.method != "POST":
        return _page(frame, sources, saved, None)
    check_csrf()
    layout, problems = placements_from(sources, request.form)
    tiles = FrameTiles(frame.config, sources, frame.plugins.directory, layout)
    problems += tiles.problems
    if request.form.get(ACTION) == SAVE and not problems:
        _save(frame, {source.key for source in sources}, saved, layout)
        return redirect(url_for("tiles_page"))
    return _page(frame, sources, layout, problems)


def _info_lines(frame: Frame) -> list[str]:
    """The lines of the photo info tile: of the shown photo, else a sample."""
    info = PhotoInfo.read(info_file(frame.path(PHOTO))) or SAMPLE_INFO
    return info.tile_lines(frame.config.get("language"))


def _page(
    frame: Frame,
    sources: list[TileSource],
    layout: list[Placement],
    problems: list[str] | None,
) -> Any:
    """The page with ``layout``; ``problems`` of the form (``None``: of the saved
    layout)."""
    tiles = FrameTiles(frame.config, sources, frame.plugins.directory, layout)
    by_source = {placement.source: placement for placement in layout}
    preview = preview_png(tiles, clean_file(frame.path(PHOTO)))
    return render_template(
        "tiles.html",
        plugins=frame.plugins.plugins,
        not_loaded=frame.plugins.not_loaded,
        rows=[Row(source, by_source.get(source.key)) for source in sources],
        grid=tiles.grid,
        problems=tiles.problems if problems is None else problems,
        preview=base64.b64encode(preview).decode(),
        weather_key=TILE_KEY,
        info_key=INFO_KEY,
        sizes=TileSize,
        edges=Edge,
        themes=ThemeName,
        theme=frame.config.get("tile_theme"),
    )


def register(app: Flask) -> None:
    app.add_url_rule("/plugins/tiles", view_func=tiles_page, methods=("GET", "POST"))
