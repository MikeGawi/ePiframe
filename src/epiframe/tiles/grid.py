"""The grid of tiles on the upright display.

The cells have a fixed size in pixels (a readable font needs pixels, not a
share of the display): ``tile_cell``, by default about a fifth of the longer side
(800x480: 160 px, 5x3 cells; 250x122: 48 px, 5x2 cells). The grid lies inside the
safe margins, centered, with its edges and the cells on multiples of 8 pixels
(the partial refresh of a tile's window needs whole bytes of the panel).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol, Self

from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.model import (
    AreaKind,
    Edge,
    PhotoArea,
    Placement,
    TileOption,
    TileSize,
)

STEP = 8  # pixels: the cells and the edges of the grid are multiples of it
AUTO_PARTS = 5  # the automatic cell: this many on the longer side
SMALLEST = 16  # pixels

Box = tuple[int, int, int, int]  # left, top, right, bottom (right, bottom outside)
Cell = tuple[int, int]  # column, row


class Settings(Protocol):
    def get(self, name: str) -> str: ...

    def getint(self, name: str) -> int: ...


def auto_cell(width: int, height: int) -> int:
    """The cell for a display of ``width`` x ``height`` without ``tile_cell``."""
    return max(max(width, height) // AUTO_PARTS // STEP * STEP, SMALLEST)


def check_cell(value: str) -> None:
    """``tile_cell``: empty (automatic) or pixels, a multiple of 8; raise
    ``ValueError`` otherwise."""
    if not value.strip():
        return
    cell = int(value)
    if cell < SMALLEST or cell % STEP:
        raise ValueError(f"A cell must be a multiple of {STEP}, at least {SMALLEST}")


# the tiles of ePiframe itself (keys with a dot) that its settings turn off
CORE_OFF = {
    "epiframe.weather": (
        "weather: not a tile now (Weather: show_weather is off or position isn't 4)"
    ),
    "epiframe.photo_info": (
        "photo info: not a tile now"
        " (Photo info: show_photo_info is off or info_position isn't 4)"
    ),
}


def _up(value: int) -> int:
    return -(-value // STEP) * STEP


def upright_size(config: Settings) -> tuple[int, int]:
    """The display as the viewer sees it (a vertical frame: turned)."""
    width, height = config.getint("image_width"), config.getint("image_height")
    return (width, height) if config.getint("horizontal") else (height, width)


def cell_setting(config: Settings) -> int | None:
    """``tile_cell`` (``None``: empty, the size of the display decides)."""
    cell = config.get("tile_cell").strip()
    return int(cell) if cell else None


@dataclass(frozen=True)
class Grid:
    """``columns`` x ``rows`` cells of ``cell`` pixels from (``left``, ``top``) of
    the upright display of ``size``."""

    size: tuple[int, int]
    cell: int
    columns: int
    rows: int
    left: int
    top: int

    @classmethod
    def make(
        cls, size: tuple[int, int], margins: SafeMargins, cell: int | None = None
    ) -> Self:
        cell = cell or auto_cell(*size)
        left, top, right, bottom = margins.bounds(size)
        left, top = _up(left), _up(top)
        columns = max((right - left) // cell, 0)
        rows = max((bottom - top) // cell, 0)
        spare_x = (right - left - columns * cell) // 2 // STEP * STEP
        spare_y = (bottom - top - rows * cell) // 2 // STEP * STEP
        return cls(size, cell, columns, rows, left + spare_x, top + spare_y)

    @classmethod
    def from_config(cls, config: Settings) -> Self:
        return cls.make(
            upright_size(config), SafeMargins.from_config(config), cell_setting(config)
        )

    # ------------------------------------------------------------- the cells

    def cells(self, placement: Placement) -> set[Cell]:
        """The cells ``placement`` takes (outside the grid too)."""
        if placement.size is TileSize.STRIP:
            return self._strip_cells(placement.edge)
        columns, rows = placement.span
        return {
            (placement.column + column, placement.row + row)
            for column in range(columns)
            for row in range(rows)
        }

    def _strip_cells(self, edge: Edge) -> set[Cell]:
        if edge.vertical:
            column = 0 if edge is Edge.LEFT else self.columns - 1
            return {(column, row) for row in range(self.rows)}
        return self._row_cells(0 if edge is Edge.TOP else self.rows - 1)

    def _row_cells(self, row: int) -> set[Cell]:
        return {(column, row) for column in range(self.columns)}

    def span(self, placement: Placement) -> tuple[int, int]:
        """Columns and rows of ``placement`` (a strip: as long as the grid)."""
        if placement.size is not TileSize.STRIP:
            return placement.span
        return (1, self.rows) if placement.edge.vertical else (self.columns, 1)

    def inside(self, placement: Placement) -> bool:
        cells = self.cells(placement)
        return bool(cells) and all(
            0 <= column < self.columns and 0 <= row < self.rows for column, row in cells
        )

    def box(self, placement: Placement) -> Box:
        """The pixels of ``placement`` on the upright display."""
        cells = self.cells(placement)
        columns = [column for column, _ in cells]
        rows = [row for _, row in cells]
        return (
            self.left + min(columns) * self.cell,
            self.top + min(rows) * self.cell,
            self.left + (max(columns) + 1) * self.cell,
            self.top + (max(rows) + 1) * self.cell,
        )

    # -------------------------------------------------------------- the photo

    def all_cells(self) -> set[Cell]:
        return {
            (column, row) for column in range(self.columns) for row in range(self.rows)
        }

    def area_fits(self, area: PhotoArea) -> bool:
        """Whether the cells of ``area`` lie inside the grid (a half or the whole
        display always do)."""
        if area.kind is not AreaKind.CELLS:
            return True
        return (
            area.column + area.columns <= self.columns
            and area.row + area.rows <= self.rows
        )

    def area_cells(self, area: PhotoArea) -> set[Cell]:
        """The cells of the photo ``area`` (all: the whole display, an area that
        doesn't fit, a grid of one cell across)."""
        columns, rows = self.columns, self.rows
        first, size = {
            AreaKind.LEFT: ((0, 0), (_bigger_half(columns), rows)),
            AreaKind.RIGHT: ((columns // 2, 0), (_bigger_half(columns), rows)),
            AreaKind.TOP: ((0, 0), (columns, _bigger_half(rows))),
            AreaKind.BOTTOM: ((0, rows // 2), (columns, _bigger_half(rows))),
            AreaKind.CELLS: ((area.column, area.row), (area.columns, area.rows)),
        }.get(area.kind, ((0, 0), (columns, rows)))
        if not self.area_fits(area):
            first, size = (0, 0), (columns, rows)
        return {
            (first[0] + column, first[1] + row)
            for column in range(size[0])
            for row in range(size[1])
        }

    def area_box(self, area: PhotoArea) -> Box:
        """The pixels of the photo ``area`` on the upright display: its cells, up
        to the edge of the display where they reach the edge of the grid."""
        width, height = self.size
        cells = self.area_cells(area)  # the whole display: all of them
        if cells in (set(), self.all_cells()):
            return 0, 0, width, height
        columns = [column for column, _ in cells]
        rows = [row for _, row in cells]
        first = (min(columns), min(rows))
        last = (max(columns) + 1, max(rows) + 1)
        return (
            self._x(first[0], 0),
            self._y(first[1], 0),
            self._x(last[0], width),
            self._y(last[1], height),
        )

    def _x(self, column: int, edge: int) -> int:
        """The left side of ``column``; ``edge`` on the edge of the grid."""
        return self.left + column * self.cell if 0 < column < self.columns else edge

    def _y(self, row: int, edge: int) -> int:
        return self.top + row * self.cell if 0 < row < self.rows else edge

    def outside(self, area: PhotoArea) -> SafeMargins:
        """The edges of the display outside the photo ``area`` (the viewer's
        view)."""
        width, height = self.size
        left, top, right, bottom = self.area_box(area)
        return SafeMargins(left, top, width - right, height - bottom)

    def reserved(
        self, placements: list[Placement], area: PhotoArea | None = None
    ) -> SafeMargins:
        """The edges of the display left out of the photo (as the viewer sees
        them): outside the photo ``area`` and the strips that touch it; the photo
        is fitted into the rest."""
        area = area or PhotoArea()
        outside = self.outside(area)
        sides = {edge: getattr(outside, edge.value) for edge in Edge}
        for strip in self._touching(placements, area):
            sides[strip.edge] = max(sides[strip.edge], self._strip_side(strip))
        return SafeMargins(*(sides[edge] for edge in Edge))

    def _touching(
        self, placements: list[Placement], area: PhotoArea
    ) -> list[Placement]:
        """The strips of ``placements`` on a cell of the photo ``area``."""
        photo = self.area_cells(area)
        strips = [one for one in placements if one.size is TileSize.STRIP]
        return [strip for strip in strips if self.cells(strip) & photo]

    def _strip_side(self, strip: Placement) -> int:
        """How far ``strip`` reaches from its edge of the display."""
        width, height = self.size
        left, top, right, bottom = self.box(strip)
        return {
            Edge.LEFT: right,
            Edge.TOP: bottom,
            Edge.RIGHT: width - left,
            Edge.BOTTOM: height - top,
        }[strip.edge]


def _bigger_half(cells: int) -> int:
    """The photo's part of a half: the bigger one (5 cells: 3)."""
    return -(-cells // 2)


Options = Mapping[str, Sequence[TileOption]]  # the settings of the tiles of a source


def problems(
    grid: Grid,
    placements: list[Placement],
    sizes: dict[str, list[TileSize]],
    names: dict[str, str] | None = None,
    options: Options | None = None,
) -> list[str]:
    """What is wrong with ``placements`` (the declared ``sizes`` of each source,
    ``names`` for the messages, the ``options`` of their tiles): unknown sources,
    sizes not declared, wrong settings, a second tile of a source without
    settings, outside the grid, two tiles on one cell."""
    checks = _Checks(grid, sizes, options or {}, names or {})
    return [problem for one in placements if (problem := checks.problem(one))]


@dataclass
class _Checks:
    """The checks of the placements one after another: the cells taken and the
    sources placed by the tiles before."""

    grid: Grid
    sizes: dict[str, list[TileSize]]
    options: Options
    names: dict[str, str]
    taken: dict[Cell, str] = field(default_factory=dict)
    placed: set[str] = field(default_factory=set)

    def problem(self, placement: Placement) -> str:
        """What is wrong with ``placement`` (empty: it is placed)."""
        problem = self._found(placement, self.names.get(placement.source))
        if not problem:
            self.placed.add(placement.source)
        return problem

    def _found(self, placement: Placement, name: str | None) -> str:
        source = placement.source
        name = name or source
        return (
            _problem(self.grid, placement, self.sizes, name)
            or _settings_problem(placement, self.options.get(source, ()), name)
            or _again(source, name, self.placed, self.options)
            or _overlap(self.grid.cells(placement), self.taken, name)
        )


def _settings_problem(
    placement: Placement, options: Sequence[TileOption], name: str
) -> str:
    """The first wrong setting of ``placement`` (settings of no option don't
    count: an older version of the plugin may have had them)."""
    values = placement.values
    for option in options:
        if option.name in values and (wrong := option.problem(values[option.name])):
            return f"{name}: {option.label}: {wrong}"
    return ""


def _again(source: str, name: str, placed: set[str], options: Options) -> str:
    """A second tile of ``source``: only for a source with settings."""
    if source in placed and not options.get(source):
        return f"{name}: one tile only (its tiles have no settings)"
    return ""


def _overlap(cells: set[Cell], taken: dict[Cell, str], name: str) -> str:
    """Take ``cells`` for ``name`` unless another tile has one of them."""
    for cell in sorted(cells):
        if cell in taken:
            return f"{name} overlaps {taken[cell]}"
    taken.update(dict.fromkeys(cells, name))
    return ""


def _problem(
    grid: Grid, placement: Placement, sizes: dict[str, list[TileSize]], name: str
) -> str:
    if placement.source not in sizes:
        return CORE_OFF.get(
            placement.source,
            f"{name}: no tile (the plugin is off, missing or draws none)",
        )
    if placement.size not in sizes[placement.source]:
        return f"{name}: no {placement.size} tile"
    if not grid.inside(placement):
        return f"{name}: {placement.text()} is outside the grid"
    return ""


def valid(
    grid: Grid,
    placements: list[Placement],
    sizes: dict[str, list[TileSize]],
    options: Options | None = None,
) -> list[Placement]:
    """The placements without problems, in order (a later overlapping one goes)."""
    kept: list[Placement] = []
    for placement in placements:
        if not problems(grid, [*kept, placement], sizes, options=options):
            kept.append(placement)
    return kept
