"""The Tiles page of the WebUI (a tab of Plugins): where each tile source has its
tile, with a preview of the real tiles on the current photo.

*Preview* draws the values of the form without saving them; *Save* checks them
(declared sizes, inside the grid, no two tiles on one cell), writes ``tiles.cfg``
and puts them on the photo: the overlays again, or a new conversion when a strip
or the photo area changed (the photo is fitted into the rest). Saved entries of
sources that are not offered now (a plugin turned off) are kept. The photo area
is kept in the settings (``[Display] photo_area``, ``photo_area_cells``,
``photo_area_color``).
"""

import base64
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from flask import Flask, flash, redirect, render_template, request, url_for

from epiframe.config.changes import UnsavedSettings
from epiframe.config.property import ConfigError, ValueSource
from epiframe.core.audit import audit
from epiframe.photos import stamp as info_stamp
from epiframe.photos.info import PhotoInfo, info_file
from epiframe.photos.stamp import TILE_KEY as INFO_KEY
from epiframe.service.frame import Frame
from epiframe.tiles.area import AreaColor, area_color
from epiframe.tiles.compose import FrameTiles, TileSource
from epiframe.tiles.layout import LAYOUT_FILE, read_layout, write_layout
from epiframe.tiles.model import (
    AreaKind,
    Edge,
    PhotoArea,
    Placement,
    TileSize,
    parse_cells,
)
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


AREA_SETTINGS = ("photo_area", "photo_area_cells", "photo_area_color")


@dataclass(frozen=True)
class AreaForm:
    """The photo area of the form: the values of its settings."""

    kind: str
    cells: str
    color: str

    @classmethod
    def of(cls, config: ValueSource) -> "AreaForm":
        return cls(*(config.get(name) for name in AREA_SETTINGS))

    @classmethod
    def from_form(cls, form: Mapping[str, str], saved: "AreaForm") -> "AreaForm":
        """The values of ``form`` (the ``saved`` ones where it has none)."""
        parts = [form.get(f"area-{part}", "") for part in AREA_PARTS]
        cells = ",".join(parts) if all(parts) else saved.cells
        return cls(
            form.get("area", saved.kind), cells, form.get("area-color", saved.color)
        )

    @property
    def values(self) -> dict[str, str]:
        return dict(
            zip(AREA_SETTINGS, (self.kind, self.cells, self.color), strict=True)
        )

    def area(self) -> PhotoArea:
        return PhotoArea.from_config(_Values(self.values))

    def numbers(self) -> list[int]:
        """First column, first row, columns, rows (from 1) for the form."""
        try:
            column, row, columns, rows = parse_cells(self.cells)
        except ValueError:
            return [1, 1, 1, 1]
        return [column + 1, row + 1, columns, rows]

    def problems(self) -> list[str]:
        wrong = []
        if self.kind not in AreaKind.values():
            wrong.append("photo area: an unknown place")
        if self.color not in AreaColor.values():
            wrong.append("photo area: an unknown color")
        return wrong


AREA_PARTS = ("column", "row", "columns", "rows")


@dataclass(frozen=True)
class _Values:
    values: dict[str, str]

    def get(self, name: str) -> str:
        return self.values[name]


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
                    int(form.get(f"columns-{key}", "1")),
                    int(form.get(f"rows-{key}", "1")),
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


@dataclass(frozen=True)
class Arrangement:
    """The tiles and the photo area (saved or of the form)."""

    layout: list[Placement]
    area: AreaForm

    def fits_again(self, other: "Arrangement") -> bool:
        """Whether the photo is fitted again for ``other`` (another strip or
        photo area)."""
        return _strips(self.layout) != _strips(other.layout) or self.area != other.area


def _save(
    frame: Frame, offered: set[str], saved: Arrangement, new: Arrangement
) -> bool:
    """Save the tiles and the photo area; whether they are saved."""
    if new.area != saved.area and not _save_area(frame, new.area):
        return False
    kept = [one for one in saved.layout if one.source not in offered]
    write_layout(frame.plugins.directory / LAYOUT_FILE, new.layout + kept)
    audit(who(), "tiles saved")
    _show_saved(frame, fitted=saved.fits_again(new))
    return True


def _show_saved(frame: Frame, *, fitted: bool) -> None:
    """Show the saved tiles: the photo ``fitted`` again or only the overlays."""
    if fitted:
        frame.redisplay()
        flash("Saved. The frame converts the photo again for its new place.", "success")
    else:
        frame.overlays()
        flash("Saved. The frame shows the tiles after its refresh.", "success")


def _save_area(frame: Frame, area: AreaForm) -> bool:
    """Save the settings of the photo ``area``; whether they are saved."""
    try:
        frame.change_settings(area.values)
    except (ConfigError, UnsavedSettings) as error:
        flash(f"Not saved: {error}")
        return False
    audit(who(), f"photo area set: {area.kind}")
    return True


@level_required(Level.ADMIN)
def tiles_page() -> Any:
    frame = context().frame
    frame.refresh()
    sources = tile_sources(
        frame.config, frame.plugins, SAMPLE_WEATHER, _info_lines(frame)
    )
    saved = Arrangement(
        read_layout(frame.plugins.directory / LAYOUT_FILE), AreaForm.of(frame.config)
    )
    if request.method != "POST":
        return _page(frame, sources, saved, None)
    check_csrf()
    return _posted(frame, sources, saved)


def _posted(frame: Frame, sources: list[TileSource], saved: Arrangement) -> Any:
    """Preview or save the form."""
    layout, problems = placements_from(sources, request.form)
    new = Arrangement(layout, AreaForm.from_form(request.form, saved.area))
    problems += new.area.problems()
    tiles = FrameTiles(
        frame.config, sources, frame.plugins.directory, layout, new.area.area()
    )
    problems += tiles.problems
    offered = {source.key for source in sources}
    saving = request.form.get(ACTION) == SAVE and not problems
    if saving and _save(frame, offered, saved, new):
        return redirect(url_for("tiles_page"))
    return _page(frame, sources, new, problems)


def _info_lines(frame: Frame) -> list[str]:
    """The lines of the photo info tile: of the shown photo, else a sample."""
    stored = PhotoInfo.read(info_file(frame.path(PHOTO)))
    info = info_stamp.shown_info(frame.config, stored) or SAMPLE_INFO
    return info.tile_lines(frame.config.get("language"))


def _page(
    frame: Frame,
    sources: list[TileSource],
    shown: Arrangement,
    problems: list[str] | None,
) -> Any:
    """The page with the tiles and the photo area ``shown``; ``problems`` of the
    form (``None``: of the saved layout)."""
    layout, area = shown.layout, shown.area
    tiles = FrameTiles(
        frame.config, sources, frame.plugins.directory, layout, area.area()
    )
    by_source = {placement.source: placement for placement in layout}
    rest = area_color(frame.config, area.color)
    preview = preview_png(tiles, clean_file(frame.path(PHOTO)), rest)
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
        area=area,
        area_numbers=dict(zip(AREA_PARTS, area.numbers(), strict=True)),
        area_kinds=AreaKind.values(),
        area_colors=AreaColor.values(),
    )


def register(app: Flask) -> None:
    app.add_url_rule("/plugins/tiles", view_func=tiles_page, methods=("GET", "POST"))
