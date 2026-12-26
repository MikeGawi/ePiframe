"""The preview of the tiles in the WebUI: the clean converted photo, the tiles drawn
by their sources (the weather with a sample, the photo info of the shown photo or a
sample) and the grid of cells over it."""

import io
from datetime import datetime
from itertools import product
from pathlib import Path

from PIL import Image, ImageDraw

from epiframe.photos.info import PhotoInfo
from epiframe.tiles.compose import FrameTiles
from epiframe.tiles.grid import Cell
from epiframe.tiles.theme import WHITE, Color
from epiframe.weather.openweather import Weather

SAMPLE_WEATHER = Weather(21.0, "02d")
SAMPLE_INFO = PhotoInfo(datetime(2024, 7, 14), "Paris, France", "A day by the river")
GRID_COLOR = (13, 110, 253)  # the WebUI's blue: no display shows it
AREA_COLOR = (25, 135, 84)  # the WebUI's green: around the photo area
LINE = 1
FRAME = 3  # around a placed tile


def preview_png(tiles: FrameTiles, clean: Path | None, rest: Color = WHITE) -> bytes:
    """The preview as PNG; without the ``clean`` photo on a white display. The
    display outside the photo area has the ``rest`` color."""
    image = _photo(tiles, clean)
    _rest(image, tiles, rest)
    tiles.draw_on(image, None)
    _grid(image, tiles)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _photo(tiles: FrameTiles, clean: Path | None) -> Image.Image:
    size = tiles.grid.size
    if clean is None or not clean.is_file():
        return Image.new("RGB", size, "white")
    with Image.open(clean) as stored:
        upright = tiles.orientation.upright(stored).convert("RGB")
    return upright if upright.size == size else upright.resize(size)


def _rest(image: Image.Image, tiles: FrameTiles, color: Color) -> None:
    """The display outside the photo area in its color: the photo of the saved
    area may lie there (the frame fits it again after *Save*)."""
    if tiles.area.whole:
        return
    left, top, right, bottom = tiles.grid.area_box(tiles.area)
    photo = image.crop((left, top, right, bottom))
    image.paste(color, (0, 0, *image.size))
    image.paste(photo, (left, top))
    draw = ImageDraw.Draw(image)
    draw.rectangle((left, top, right - 1, bottom - 1), outline=AREA_COLOR, width=FRAME)


def _grid(image: Image.Image, tiles: FrameTiles) -> None:
    """The free cells as thin lines, the placed tiles framed."""
    grid = tiles.grid
    draw = ImageDraw.Draw(image)
    for column, row in _free_cells(tiles):
        left = grid.left + column * grid.cell
        top = grid.top + row * grid.cell
        box = (left, top, left + grid.cell - 1, top + grid.cell - 1)
        draw.rectangle(box, outline=GRID_COLOR, width=LINE)
    for placement in tiles.placements:
        left, top, right, bottom = grid.box(placement)
        box = (left, top, right - 1, bottom - 1)
        draw.rectangle(box, outline=GRID_COLOR, width=FRAME)


def _free_cells(tiles: FrameTiles) -> list[Cell]:
    grid = tiles.grid
    placed = {cell for one in tiles.placements for cell in grid.cells(one)}
    cells = product(range(grid.columns), range(grid.rows))
    return [cell for cell in cells if cell not in placed]
