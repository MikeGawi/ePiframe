"""What a tile is: its size, its place in the grid and the picture a plugin draws.

Like the widgets of a phone's home screen, a plugin declares the sizes it can
draw (:meth:`~epiframe.plugins.base.Plugin.tile_sizes`) and draws different
content for each (:meth:`~epiframe.plugins.base.Plugin.draw_tile`):

- ``small``: one cell; ``wide``: two cells side by side; ``large``: 2x2 cells;
- ``strip``: a whole column or row at an edge of the grid; the photo is fitted
  into the rest of the display (a reserved strip, e.g. a calendar beside it).

Each tile source (a plugin, the weather stamp) has one tile at most, and two
tiles never share a cell.
"""

from dataclasses import dataclass, field
from enum import StrEnum

from PIL import Image

from epiframe.photos.model import Photo
from epiframe.tiles.theme import LIGHT, Theme, ThemeName


class TileSize(StrEnum):
    SMALL = "small"
    WIDE = "wide"
    LARGE = "large"
    STRIP = "strip"

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]

    @property
    def cells(self) -> tuple[int, int]:
        """Columns and rows of the tile (a strip: as long as the grid)."""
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


@dataclass(frozen=True)
class Placement:
    """Where the tile of ``source`` (a plugin folder) is: the cell of its top-left
    corner, or the edge of a strip."""

    source: str
    size: TileSize
    column: int = 0
    row: int = 0
    edge: Edge = Edge.LEFT  # only for a strip
    theme: ThemeName | None = None  # None: the one of tile_theme

    def text(self) -> str:
        """For people: ``wide at column 2, row 1`` or ``strip at the right``."""
        if self.size is TileSize.STRIP:
            return f"strip at the {self.edge}"
        return f"{self.size} at column {self.column + 1}, row {self.row + 1}"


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

    @property
    def width(self) -> int:
        return self.image.width

    @property
    def height(self) -> int:
        return self.image.height
