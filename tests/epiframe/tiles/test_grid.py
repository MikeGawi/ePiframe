import pytest

from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.grid import (
    Grid,
    auto_cell,
    check_cell,
    problems,
    upright_size,
    valid,
)
from epiframe.tiles.model import Edge, Placement, TileOption, TileSize

SIZES = {
    "clock": [TileSize.SMALL, TileSize.WIDE],
    "calendar": [TileSize.LARGE, TileSize.STRIP],
}


@pytest.mark.parametrize(
    ("size", "cell"), [((800, 480), 160), ((250, 122), 48), ((60, 40), 16)]
)
def test_auto_cell(size: tuple[int, int], cell: int) -> None:
    assert auto_cell(*size) == cell


@pytest.mark.parametrize("value", ["", " ", "16", "160"])
def test_cell_values(value: str) -> None:
    check_cell(value)


@pytest.mark.parametrize("value", ["8", "100", "x"])
def test_wrong_cell_values(value: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - int() or our message
        check_cell(value)


def test_grid_of_800x480() -> None:
    grid = Grid.make((800, 480), SafeMargins())

    assert (grid.cell, grid.columns, grid.rows) == (160, 5, 3)
    assert (grid.left, grid.top) == (0, 0)


def test_grid_is_centered_inside_the_margins_on_whole_bytes() -> None:
    grid = Grid.make((800, 480), SafeMargins(left=5, top=3, right=0, bottom=20), 100)

    # 8..800 has 7 cells (700 px), 92 px spare: 40 before (a multiple of 8)
    assert (grid.columns, grid.rows) == (7, 4)
    assert (grid.left, grid.top) == (48, 32)
    assert grid.left % 8 == grid.top % 8 == 0


def test_cells_and_boxes() -> None:
    grid = Grid.make((800, 480), SafeMargins())

    wide = Placement("clock", TileSize.WIDE, column=3, row=2)
    assert grid.cells(wide) == {(3, 2), (4, 2)}
    assert grid.box(wide) == (480, 320, 800, 480)
    large = Placement("calendar", TileSize.LARGE, column=0, row=1)
    assert grid.box(large) == (0, 160, 320, 480)
    assert grid.inside(wide)
    assert not grid.inside(Placement("clock", TileSize.WIDE, column=4, row=0))


def test_cells_of_any_rectangle() -> None:
    grid = Grid.make((800, 480), SafeMargins())
    cells = Placement("calendar", TileSize.CELLS, 1, 0, columns=3, rows=2)

    assert grid.cells(cells) == {(1, 0), (2, 0), (3, 0), (1, 1), (2, 1), (3, 1)}
    assert grid.box(cells) == (160, 0, 640, 320)
    assert grid.span(cells) == (3, 2)
    assert grid.inside(cells)
    assert not grid.inside(Placement("calendar", TileSize.CELLS, 3, 0, columns=3))
    strip = Placement("calendar", TileSize.STRIP, edge=Edge.TOP)
    assert grid.span(strip) == (5, 1)
    assert grid.span(Placement("calendar", TileSize.STRIP)) == (1, 3)


@pytest.mark.parametrize(
    ("edge", "box"),
    [
        (Edge.LEFT, (0, 0, 160, 480)),
        (Edge.RIGHT, (640, 0, 800, 480)),
        (Edge.TOP, (0, 0, 800, 160)),
        (Edge.BOTTOM, (0, 320, 800, 480)),
    ],
)
def test_strips(edge: Edge, box: tuple[int, int, int, int]) -> None:
    grid = Grid.make((800, 480), SafeMargins())

    assert grid.box(Placement("calendar", TileSize.STRIP, edge=edge)) == box


def test_no_grid_without_room() -> None:
    grid = Grid.make((100, 100), SafeMargins(60, 60, 60, 60), 16)

    assert (grid.columns, grid.rows) == (0, 0)
    assert not grid.inside(Placement("calendar", TileSize.STRIP))
    assert not grid.inside(Placement("clock", TileSize.SMALL))


def test_reserved_edges_of_the_strips() -> None:
    grid = Grid.make((800, 480), SafeMargins(right=10), 160)
    placements = [
        Placement("calendar", TileSize.STRIP, edge=Edge.RIGHT),
        Placement("clock", TileSize.SMALL),
    ]

    # 4 columns from x=72: the strip is 552..712, the photo ends at 552
    assert grid.reserved(placements) == SafeMargins(0, 0, 800 - 552, 0)
    top = Placement("calendar", TileSize.STRIP, edge=Edge.TOP)
    bottom = Placement("calendar", TileSize.STRIP, edge=Edge.BOTTOM)
    left = Placement("calendar", TileSize.STRIP, edge=Edge.LEFT)
    assert grid.reserved([top]) == SafeMargins(0, 160, 0, 0)
    assert grid.reserved([bottom]) == SafeMargins(0, 0, 0, 160)
    assert grid.reserved([left]) == SafeMargins(72 + 160, 0, 0, 0)


def test_problems() -> None:
    grid = Grid.make((800, 480), SafeMargins())
    placements = [
        Placement("calendar", TileSize.STRIP, edge=Edge.LEFT),
        Placement("clock", TileSize.SMALL, column=0, row=2),  # on the strip
        Placement("clock", TileSize.LARGE),
        Placement("clock", TileSize.WIDE, column=4),
        Placement("gone", TileSize.SMALL),
        Placement("epiframe.weather", TileSize.SMALL, column=1),
    ]

    assert problems(grid, placements, SIZES, {"clock": "Clock"}) == [
        "Clock overlaps calendar",
        "Clock: no large tile",
        "Clock: wide at column 5, row 1 is outside the grid",
        "gone: no tile (the plugin is off, missing or draws none)",
        "weather: not a tile now (Weather: show_weather is off or position isn't 4)",
    ]
    assert valid(grid, placements, SIZES) == placements[:1]


LOOK = TileOption("look", "Look", "plain", ["plain", "bold"])


def test_problems_of_tiles_with_settings() -> None:
    grid = Grid.make((800, 480), SafeMargins())
    sizes = SIZES | {"info/text": [TileSize.SMALL]}
    options = {"info/text": [LOOK]}
    placements = [
        Placement("clock", TileSize.SMALL, 2, 0),
        Placement("clock", TileSize.SMALL, 0, 0),  # a second one: no settings
        Placement("info/text", TileSize.SMALL, 0, 1, settings=(("look", "bold"),)),
        Placement("info/text", TileSize.SMALL, 1, 1, settings=(("look", "huge"),)),
        Placement("info/text", TileSize.SMALL, 2, 1, settings=(("gone", "x"),)),
    ]
    names = {"clock": "Clock", "info/text": "Info: Text"}

    assert problems(grid, placements, sizes, names, options) == [
        "Clock: one tile only (its tiles have no settings)",
        "Info: Text: Look: not one of plain, bold: huge",
    ]
    assert valid(grid, placements, sizes, options) == [
        placements[0],
        placements[2],
        placements[4],
    ]


def test_a_tile_left_out_is_not_placed() -> None:
    grid = Grid.make((800, 480), SafeMargins())
    placements = [
        Placement("clock", TileSize.SMALL, 9, 9),  # outside the grid
        Placement("clock", TileSize.SMALL, 0, 0),
    ]

    assert problems(grid, placements, SIZES, {"clock": "Clock"}) == [
        "Clock: small at column 10, row 10 is outside the grid"
    ]


def test_upright_size() -> None:
    class Config:
        def __init__(self, horizontal: int) -> None:
            self.values = {
                "image_width": 800,
                "image_height": 480,
                "horizontal": horizontal,
            }

        def get(self, name: str) -> str:
            return str(self.values[name])

        def getint(self, name: str) -> int:
            return self.values[name]

    assert upright_size(Config(1)) == (800, 480)
    assert upright_size(Config(0)) == (480, 800)
