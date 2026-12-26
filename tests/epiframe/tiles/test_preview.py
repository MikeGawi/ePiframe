import io
from pathlib import Path

import pytest
from PIL import Image

from epiframe.tiles.compose import FrameTiles, TileSource
from epiframe.tiles.model import AreaKind, PhotoArea, Placement, TileSize
from epiframe.tiles.preview import AREA_COLOR, GRID_COLOR, preview_png
from tests.epiframe.tiles.test_compose import Config, black


def tiles(config: Config, placements: list[Placement]) -> FrameTiles:
    source = TileSource("clock", "Clock", [TileSize.SMALL], black)
    return FrameTiles(config, [source], Path("unused"), placements)


def image(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png)).convert("RGB")


def test_without_a_photo() -> None:
    shown = image(
        preview_png(tiles(Config(), [Placement("clock", TileSize.SMALL)]), None)
    )

    assert shown.size == (800, 480)
    assert shown.getpixel((80, 80)) == (0, 0, 0)  # the tile
    assert shown.getpixel((161, 200)) == (255, 255, 255)  # a free cell
    assert shown.getpixel((160, 200)) == GRID_COLOR  # its line
    assert shown.getpixel((1, 1)) == GRID_COLOR  # the frame of the tile


@pytest.mark.parametrize(
    ("stored", "horizontal"), [((800, 480), "0"), ((400, 240), "1")]
)
def test_on_the_clean_photo(
    tmp_path: Path, stored: tuple[int, int], horizontal: str
) -> None:
    clean = tmp_path / "clean_photo.bmp"
    Image.new("RGB", stored, "red").save(clean)

    shown = image(preview_png(tiles(Config(horizontal=horizontal), []), clean))

    # upright (a vertical frame: turned), at the size of the display
    assert shown.size == ((480, 800) if horizontal == "0" else (800, 480))
    assert shown.getpixel((80, 80)) == (255, 0, 0)


def test_missing_photo(tmp_path: Path) -> None:
    shown = image(preview_png(tiles(Config(), []), tmp_path / "gone.bmp"))

    assert shown.getpixel((80, 80)) == (255, 255, 255)


def test_photo_area(tmp_path: Path) -> None:
    clean = tmp_path / "clean_photo.bmp"
    Image.new("RGB", (800, 480), "red").save(clean)
    source = TileSource("clock", "Clock", [TileSize.SMALL], black)
    frame = FrameTiles(Config(), [source], Path("unused"), [], PhotoArea(AreaKind.LEFT))

    shown = image(preview_png(frame, clean, (0, 0, 0)))

    assert shown.getpixel((240, 240)) == (255, 0, 0)  # the photo
    assert shown.getpixel((700, 100)) == (0, 0, 0)  # the rest
    assert shown.getpixel((478, 240)) == AREA_COLOR  # around the area
