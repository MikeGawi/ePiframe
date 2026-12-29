import pytest

from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.area import area_color, photo_margins, rest_color
from epiframe.tiles.grid import Grid
from epiframe.tiles.model import (
    AreaKind,
    Edge,
    PhotoArea,
    Placement,
    TileSize,
    parse_cells,
)
from epiframe.tiles.theme import BLACK, RED, WHITE

GRID = Grid.make((800, 480), SafeMargins())  # 5 x 3 cells of 160 px
CENTERED = Grid.make((800, 480), SafeMargins(20, 20, 20, 20))  # 4 x 2 from 80, 80


class Config:
    def __init__(self, **values: str) -> None:
        self.values = {
            "image_width": "800",
            "image_height": "480",
            "horizontal": "1",
            "safe_margin_left": "0",
            "safe_margin_top": "0",
            "safe_margin_right": "0",
            "safe_margin_bottom": "0",
            "tile_cell": "",
            "photo_area": "whole",
            "photo_area_cells": "1,1,3,2",
            "photo_area_color": "white",
            "epaper_color": "BW",
            "display_type": "SPI",
        } | values

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


@pytest.mark.parametrize(
    ("value", "cells"), [("1,1,3,2", (0, 0, 3, 2)), (" 2, 3 ,1,1", (1, 2, 1, 1))]
)
def test_parse_cells(value: str, cells: tuple[int, int, int, int]) -> None:
    assert parse_cells(value) == cells


@pytest.mark.parametrize("value", ["", "1,1,3", "1,1,3,2,1", "0,1,1,1", "a,1,1,1"])
def test_wrong_cells(value: str) -> None:
    with pytest.raises(ValueError, match=r"Four whole numbers|invalid literal"):
        parse_cells(value)


@pytest.mark.parametrize(
    ("values", "area"),
    [
        ({}, PhotoArea()),
        ({"photo_area": ""}, PhotoArea()),
        ({"photo_area": "Left"}, PhotoArea(AreaKind.LEFT)),
        ({"photo_area": "cells"}, PhotoArea(AreaKind.CELLS, 0, 0, 3, 2)),
        ({"photo_area": "cells", "photo_area_cells": "x"}, PhotoArea()),
        ({"photo_area": "corner"}, PhotoArea()),
    ],
)
def test_area_from_config(values: dict[str, str], area: PhotoArea) -> None:
    assert PhotoArea.from_config(Config(**values)) == area


@pytest.mark.parametrize(
    ("area", "columns", "rows"),
    [
        (PhotoArea(), range(5), range(3)),
        (PhotoArea(AreaKind.LEFT), range(3), range(3)),
        (PhotoArea(AreaKind.RIGHT), range(2, 5), range(3)),
        (PhotoArea(AreaKind.TOP), range(5), range(2)),
        (PhotoArea(AreaKind.BOTTOM), range(5), range(1, 3)),
        (PhotoArea(AreaKind.CELLS, 1, 1, 2, 2), range(1, 3), range(1, 3)),
        (PhotoArea(AreaKind.CELLS, 4, 0, 2, 1), range(5), range(3)),  # doesn't fit
    ],
)
def test_area_cells(area: PhotoArea, columns: range, rows: range) -> None:
    assert GRID.area_cells(area) == {(c, r) for c in columns for r in rows}


def test_area_fits() -> None:
    assert GRID.area_fits(PhotoArea(AreaKind.LEFT))
    assert GRID.area_fits(PhotoArea(AreaKind.CELLS, 3, 1, 2, 2))
    assert not GRID.area_fits(PhotoArea(AreaKind.CELLS, 3, 1, 3, 2))
    assert not GRID.area_fits(PhotoArea(AreaKind.CELLS, 0, 2, 1, 2))


@pytest.mark.parametrize(
    ("grid", "area", "box"),
    [
        (GRID, PhotoArea(), (0, 0, 800, 480)),
        (GRID, PhotoArea(AreaKind.LEFT), (0, 0, 480, 480)),
        (GRID, PhotoArea(AreaKind.RIGHT), (320, 0, 800, 480)),
        (GRID, PhotoArea(AreaKind.CELLS, 1, 1, 2, 1), (160, 160, 480, 320)),
        (GRID, PhotoArea(AreaKind.CELLS, 0, 0, 5, 3), (0, 0, 800, 480)),
        # on the edge of the grid: up to the edge of the display
        (CENTERED, PhotoArea(AreaKind.LEFT), (0, 0, 400, 480)),
        (CENTERED, PhotoArea(AreaKind.BOTTOM), (0, 240, 800, 480)),
        (CENTERED, PhotoArea(AreaKind.CELLS, 1, 0, 2, 1), (240, 0, 560, 240)),
        (Grid.make((20, 40), SafeMargins()), PhotoArea(AreaKind.LEFT), (0, 0, 20, 40)),
    ],
)
def test_area_box(grid: Grid, area: PhotoArea, box: tuple[int, ...]) -> None:
    assert (grid.left, grid.top) in ((0, 0), (80, 80))
    assert grid.area_box(area) == box


def test_outside() -> None:
    area = PhotoArea(AreaKind.CELLS, 1, 1, 2, 1)

    assert GRID.outside(area) == SafeMargins(160, 160, 320, 160)


@pytest.mark.parametrize(
    ("edge", "reserved"),
    [
        (Edge.LEFT, SafeMargins(160, 0, 320, 0)),  # touches the photo
        (Edge.TOP, SafeMargins(0, 160, 320, 0)),  # across the photo
        (Edge.RIGHT, SafeMargins(0, 0, 320, 0)),  # outside: takes nothing more
    ],
)
def test_strips_touching_the_area(edge: Edge, reserved: SafeMargins) -> None:
    strip = Placement("calendar", TileSize.STRIP, edge=edge)
    small = Placement("clock", TileSize.SMALL)

    assert GRID.reserved([strip, small], PhotoArea(AreaKind.LEFT)) == reserved


def test_photo_margins() -> None:
    safe = {"safe_margin_left": "10", "safe_margin_bottom": "30"}

    assert photo_margins(Config(**safe)) == SafeMargins(10, 0, 0, 30)
    assert photo_margins(Config(**safe, photo_area="right")) == SafeMargins(
        408,
        0,
        0,
        30,  # the grid of 4 columns inside the safe margins, from 88
    )


@pytest.mark.parametrize(
    ("values", "color"),
    [
        ({}, None),
        ({"photo_area": "left"}, "#ffffff"),
        ({"photo_area": "left", "photo_area_color": "black"}, "#000000"),
        (
            {
                "photo_area": "top",
                "photo_area_color": "accent",
                "epaper_color": "BW+Red",
            },
            "#ff0000",
        ),
    ],
)
def test_rest_color(values: dict[str, str], color: str | None) -> None:
    assert rest_color(Config(**values)) == color


def test_area_color() -> None:
    config = Config(epaper_color="BW+Red", photo_area_color="black")

    assert area_color(config) == BLACK
    assert area_color(config, " Accent") == RED
    assert area_color(config, "white") == WHITE
    assert area_color(config, "pink") == WHITE
