"""The grid of tiles on the upright display.

The cells have a fixed size in pixels (a readable font needs pixels, not a
share of the display): ``tile_cell``, by default about a fifth of the longer side
(800x480: 160 px, 5x3 cells; 250x122: 48 px, 5x2 cells). The grid lies inside the
safe margins, centered, with its edges and the cells on multiples of 8 pixels
(the partial refresh of a tile's window needs whole bytes of the panel).
"""

from dataclasses import dataclass
from typing import Protocol, Self

from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.model import Edge, Placement, TileSize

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
        columns, rows = placement.size.cells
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

    def reserved(self, placements: list[Placement]) -> SafeMargins:
        """The edges of the display the strips take (as the viewer sees them):
        the photo is fitted into the rest."""
        width, height = self.size
        sides = {edge: 0 for edge in Edge}
        for placement in placements:
            if placement.size is not TileSize.STRIP:
                continue
            left, top, right, bottom = self.box(placement)
            sides[placement.edge] = {
                Edge.LEFT: right,
                Edge.TOP: bottom,
                Edge.RIGHT: width - left,
                Edge.BOTTOM: height - top,
            }[placement.edge]
        return SafeMargins(*(sides[edge] for edge in Edge))


def problems(
    grid: Grid,
    placements: list[Placement],
    sizes: dict[str, list[TileSize]],
    names: dict[str, str] | None = None,
) -> list[str]:
    """What is wrong with ``placements`` (the declared ``sizes`` of each source,
    ``names`` for the messages): unknown sources, sizes not declared, outside the
    grid, two tiles on one cell."""
    names = names or {}
    found: list[str] = []
    taken: dict[Cell, str] = {}
    for placement in placements:
        name = names.get(placement.source, placement.source)
        problem = _problem(grid, placement, sizes, name) or _overlap(
            grid.cells(placement), taken, name
        )
        if problem:
            found.append(problem)
    return found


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
    grid: Grid, placements: list[Placement], sizes: dict[str, list[TileSize]]
) -> list[Placement]:
    """The placements without problems, in order (a later overlapping one goes)."""
    kept: list[Placement] = []
    for placement in placements:
        if not problems(grid, [*kept, placement], sizes):
            kept.append(placement)
    return kept
