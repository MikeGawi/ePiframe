"""What a tile is: its size, its place in the grid and the picture a plugin draws.

Like the widgets of a phone's home screen, a plugin declares the sizes it can
draw (:meth:`~epiframe.plugins.base.Plugin.tile_sizes`) and draws different
content for each (:meth:`~epiframe.plugins.base.Plugin.draw_tile`):

- ``small``: one cell; ``wide``: two cells side by side; ``large``: 2x2 cells;
- ``cells``: any rectangle of columns x rows (for plugins made for 2.6);
- ``strip``: a whole column or row at an edge of the grid; the photo is fitted
  into the rest of the display (a reserved strip, e.g. a calendar beside it).

Each tile source (a plugin, the weather stamp, the photo info stamp) has one tile
at most, and two tiles never share a cell. A plugin made for 2.7 can offer several
*kinds* of tile instead (:meth:`~epiframe.plugins.base.Plugin.tile_kinds`), each a
tile source of its own; a kind with settings (:class:`TileOption`) can be placed
more than once, each tile with its own values (e.g. two templates of an info tile).

The photo area (``[Display] photo_area``): the photo fills the whole display, a
half of it or a rectangle of cells; the rest is free for tiles.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from PIL import Image

from epiframe.photos.model import Photo
from epiframe.tiles.theme import LIGHT, Theme, ThemeName


class TileSize(StrEnum):
    SMALL = "small"
    WIDE = "wide"
    LARGE = "large"
    STRIP = "strip"
    CELLS = "cells"  # any rectangle of cells, chosen on the Tiles page (2.6)

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]

    @property
    def cells(self) -> tuple[int, int]:
        """Columns and rows of the tile (a strip: as long as the grid; cells: as
        its placement says)."""
        return {"small": (1, 1), "wide": (2, 1), "large": (2, 2)}.get(self, (1, 1))


class Edge(StrEnum):
    """The edge of a strip, as the viewer sees the frame."""

    LEFT = "left"
    TOP = "top"
    RIGHT = "right"
    BOTTOM = "bottom"

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]

    @property
    def vertical(self) -> bool:
        """A column (left, right), not a row."""
        return self in (Edge.LEFT, Edge.RIGHT)


def _check_name(name: str, what: str) -> None:
    if not (name.isidentifier() and name == name.lower()):
        raise ValueError(f"The {what} {name!r} isn't a lowercase identifier")


@dataclass(frozen=True)
class TileOption:
    """A setting of one placed tile, set on the *Tiles* page (2.7).

    ``name``: a lowercase identifier (the key of ``Tile.settings``), ``label``:
    for people. Without ``choices`` a text (``lines``: of several lines, e.g. a
    template); with them one of the ``choices`` (``multiple``: any of them,
    comma separated). ``check(value)`` raises ``ValueError`` saying what is wrong
    with a value (the default must pass).
    """

    name: str
    label: str
    default: str = ""
    choices: Sequence[str] = ()
    multiple: bool = False
    lines: bool = False
    help: str = ""
    check: Callable[[str], None] | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        _check_name(self.name, "setting")
        object.__setattr__(self, "choices", tuple(self.choices))
        _check_default(self)

    def problem(self, value: str) -> str:
        """What is wrong with ``value`` (empty: nothing)."""
        return self._not_chosen(value) or self._checked(value)

    def _chosen(self, value: str) -> list[str]:
        return [one for one in value.split(",") if one] if self.multiple else [value]

    def _not_chosen(self, value: str) -> str:
        wrong = [one for one in self._chosen(value) if one not in self.choices]
        if not (self.choices and wrong):
            return ""
        return f"not one of {', '.join(self.choices)}: {', '.join(wrong)}"

    def _checked(self, value: str) -> str:
        if self.check is None:
            return ""
        try:
            self.check(value)
        except ValueError as error:
            return str(error)
        return ""


def _check_default(option: TileOption) -> None:
    if problem := option.problem(option.default):
        raise ValueError(f"The default of {option.name}: {problem}")


@dataclass(frozen=True)
class TileKind:
    """A kind of tile a plugin draws (2.7): ``key`` (a lowercase identifier,
    ``Tile.kind``), ``name`` for people, its ``sizes`` and the ``options`` of one
    placed tile. A kind with options can be placed more than once."""

    key: str
    name: str
    sizes: Sequence[TileSize]
    options: Sequence[TileOption] = ()

    def __post_init__(self) -> None:
        _check_name(self.key, "tile kind")
        object.__setattr__(self, "sizes", tuple(TileSize(one) for one in self.sizes))
        object.__setattr__(self, "options", tuple(self.options))
        _check_kind(self)


def _check_kind(kind: TileKind) -> None:
    if not kind.sizes:
        raise ValueError(f"The tile kind {kind.key!r} has no sizes")
    names = [option.name for option in kind.options]
    if len(set(names)) != len(names):
        raise ValueError(f"The tile kind {kind.key!r} has a setting twice")


def defaults(options: Sequence[TileOption]) -> dict[str, str]:
    """The default values of ``options`` by name."""
    return {option.name: option.default for option in options}


def kind_key(folder: str, kind: str) -> str:
    """The tile source of the ``kind`` of the plugin in ``folder`` (its section in
    ``tiles.cfg``): ``weather/days``."""
    return f"{folder}/{kind}"


Settings = tuple[tuple[str, str], ...]  # the settings of one placed tile


@dataclass(frozen=True)
class Placement:
    """Where the tile of ``source`` (a plugin folder, or its folder and the kind:
    :func:`kind_key`) is: the cell of its top-left corner, or the edge of a strip;
    ``settings``: the values of the kind's options (names and values)."""

    source: str
    size: TileSize
    column: int = 0
    row: int = 0
    edge: Edge = Edge.LEFT  # only for a strip
    theme: ThemeName | None = None  # None: the one of tile_theme
    columns: int = 1  # only for cells
    rows: int = 1  # only for cells
    settings: Settings = ()

    def __post_init__(self) -> None:
        if min(self.columns, self.rows) < 1:
            raise ValueError("A tile has at least one column and one row")

    @property
    def values(self) -> dict[str, str]:
        """``settings`` by name."""
        return dict(self.settings)

    @property
    def span(self) -> tuple[int, int]:
        """Columns and rows of the tile (a strip: one cell, see the grid)."""
        if self.size is TileSize.CELLS:
            return self.columns, self.rows
        return self.size.cells

    def text(self) -> str:
        """For people: ``wide at column 2, row 1``, ``3 x 2 cells at column 1,
        row 1`` or ``strip at the right``."""
        if self.size is TileSize.STRIP:
            return f"strip at the {self.edge}"
        where = f"at column {self.column + 1}, row {self.row + 1}"
        if self.size is TileSize.CELLS:
            return f"{self.columns} x {self.rows} cells {where}"
        return f"{self.size} {where}"


class AreaKind(StrEnum):
    """Where the photo is: the whole display, a half (as the viewer sees it) or
    the cells of ``photo_area_cells``."""

    WHOLE = "whole"
    LEFT = "left"
    TOP = "top"
    RIGHT = "right"
    BOTTOM = "bottom"
    CELLS = "cells"

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]


AREA_PARTS = 4  # photo_area_cells: column, row, columns, rows


def parse_cells(value: str) -> tuple[int, int, int, int]:
    """``photo_area_cells`` (first column, first row, columns, rows; from 1) as
    the first cell from 0 and the size; raise ``ValueError`` when it is wrong."""
    parts = [int(part) for part in value.replace(" ", "").split(",")]
    if len(parts) != AREA_PARTS or min(parts) < 1:
        raise ValueError(
            "Four whole numbers from 1: first column, first row, columns, rows"
        )
    column, row, columns, rows = parts
    return column - 1, row - 1, columns, rows


@dataclass(frozen=True)
class PhotoArea:
    """The part of the display the photo takes (the whole display by default);
    ``column`` and ``row`` from 0, the size in cells (``CELLS`` only)."""

    kind: AreaKind = AreaKind.WHOLE
    column: int = 0
    row: int = 0
    columns: int = 1
    rows: int = 1

    @classmethod
    def from_config(cls, config: "AreaSettings") -> "PhotoArea":
        """The area of ``photo_area``; a wrong value is the whole display."""
        try:
            kind = AreaKind(config.get("photo_area").strip().lower() or "whole")
            if kind is not AreaKind.CELLS:
                return cls(kind)
            return cls(kind, *parse_cells(config.get("photo_area_cells")))
        except ValueError:
            return cls()

    @property
    def whole(self) -> bool:
        return self.kind is AreaKind.WHOLE


class AreaSettings(Protocol):
    def get(self, name: str) -> str: ...


@dataclass
class Tile:
    """The tile a plugin draws (:meth:`~epiframe.plugins.base.Plugin.draw_tile`).

    ``image`` is the tile's part of the upright photo (RGB, with the photo
    behind it, or the background color in a strip): draw on it in place, keep its
    size. ePiframe puts it back on the photo, turned and in the colors of the
    display: without dithering (texts stay sharp), apart from the ``pictures``
    (boxes in the tile, :meth:`~epiframe.tiles.paint.Painter.picture`). Draw
    with :class:`~epiframe.tiles.paint.Painter`: the ``theme`` the user chose,
    in the colors of the display, and texts that stay readable.
    """

    image: Image.Image
    size: TileSize
    edge: Edge | None  # the edge of a strip, None for the other sizes
    photo: Photo | None  # the photo on the frame (None: test-convert, convert)
    theme: Theme = LIGHT
    language: str = "en"  # [General] language: epiframe.tiles.names
    # left, top, right, bottom in the tile: dithered like the photo
    pictures: list[tuple[int, int, int, int]] = field(default_factory=list)
    # columns and rows of the grid the tile takes (a strip: as long as the grid);
    # (0, 0): those of ``size``. Lay the content out by them (2.6).
    cells: tuple[int, int] = (0, 0)
    # the kind of a plugin with tile kinds (2.7; empty: tile_sizes) and the
    # values of its options (the defaults where the placement has none)
    kind: str = ""
    settings: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.cells == (0, 0):
            self.cells = self.size.cells

    @property
    def width(self) -> int:
        return self.image.width

    @property
    def height(self) -> int:
        return self.image.height
