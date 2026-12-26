from pathlib import Path

import pytest
from PIL import Image

from epiframe.photos.stamp import (
    CORNER_CHECK_ENTRIES,
    TILE_KEY,
    check_corner,
    draw_stamp,
    draw_tile,
    info_source,
    is_on,
    is_tile,
    stamp_settings,
)
from epiframe.processing.orientation import Position, SafeMargins
from epiframe.tiles.model import Tile, TileSize
from epiframe.tiles.theme import LIGHT
from epiframe.weather.stamp import FontColor, StampSettings

LINES = ["A day by the river", "14 July 2024 · Paris, France"]
DEFAULTS = {
    "show_photo_info": "1",
    "info_position": "3",
    "info_font": "18",
    "info_font_color": "black",
    "horizontal": "1",
    "turned": "0",
    "rotation": "90",
    "safe_margin_left": "0",
    "photo_area": "whole",
    "safe_margin_top": "5",
    "safe_margin_right": "0",
    "safe_margin_bottom": "0",
}


class Config:
    def __init__(self, **values: str) -> None:
        self.values = DEFAULTS | values

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


def test_settings() -> None:
    config = Config()

    assert is_on(config)
    assert not is_on(Config(show_photo_info="0"))
    assert not is_tile(config)
    assert is_tile(Config(info_position="4"))
    assert stamp_settings(config) == StampSettings(
        18,
        FontColor.BLACK,
        Position.BOTTOM_RIGHT,
        margins=SafeMargins(0, 5, 0, 0),
    )


def values(**changes: str) -> list[str]:
    entries = dict.fromkeys(CORNER_CHECK_ENTRIES, "0")
    entries |= {"show_photo_info": "1", "info_position": "2", "position": "2"}
    entries |= {"icons_position": "2"}
    return [(entries | changes)[name] for name in CORNER_CHECK_ENTRIES]


@pytest.mark.parametrize(
    "changes",
    [
        {},  # no weather, no icons
        {"show_weather": "1", "position": "0"},
        {"busy_icon": "1", "icons_position": "1"},
        {"show_weather": "1", "busy_icon": "1", "info_position": "4"},
        {"show_weather": "1", "busy_icon": "1", "show_photo_info": "0"},
    ],
)
def test_corner_is_free(changes: dict[str, str]) -> None:
    check_corner(values(**changes))


def test_corner_of_the_weather() -> None:
    with pytest.raises(ValueError, match="corner as the weather stamp"):
        check_corner(values(show_weather="1"))


def test_corner_of_the_icons() -> None:
    with pytest.raises(ValueError, match="corner as the status icons"):
        check_corner(values(offline_icon="1"))


# ------------------------------------------------------------------ corner


def dark(image: Image.Image, box: tuple[int, int, int, int]) -> int:
    return sum(image.convert("L").crop(box).histogram()[:128])


def stamped(
    tmp_path: Path, lines: list[str], settings: StampSettings, size: int = 400
) -> Image.Image:
    path = tmp_path / "photo.bmp"
    Image.new("RGB", (size, 200), "white").save(path)
    draw_stamp(path, lines, settings)
    with Image.open(path) as image:
        return image.copy()


@pytest.mark.parametrize("corner", list(Position))
def test_stamp_in_its_corner(tmp_path: Path, corner: Position) -> None:
    image = stamped(tmp_path, LINES, StampSettings(16, FontColor.BLACK, corner))

    left = (0, 0, 200, 200)
    top = (0, 0, 400, 100)
    assert (dark(image, left) > dark(image, (200, 0, 400, 200))) is not corner.right
    assert (dark(image, top) > dark(image, (0, 100, 400, 200))) is not corner.bottom


def test_long_line_is_shortened(tmp_path: Path) -> None:
    settings = StampSettings(16, FontColor.BLACK, Position.TOP_LEFT)

    image = stamped(tmp_path, ["word " * 50], settings)

    assert dark(image, (0, 0, 15, 40)) > 0
    assert dark(image, (385, 0, 400, 40)) == 0  # within the margin


@pytest.mark.parametrize(
    ("lines", "size", "margins"),
    [
        ([], 20, SafeMargins()),  # nothing to show
        (LINES, 20, SafeMargins(left=200, right=200)),  # no room
        (LINES * 10, 20, SafeMargins()),  # too high
    ],
)
def test_nothing_drawn(
    tmp_path: Path, lines: list[str], size: int, margins: SafeMargins
) -> None:
    settings = StampSettings(size, FontColor.BLACK, Position.TOP_LEFT, margins=margins)

    image = stamped(tmp_path, lines, settings)

    assert dark(image, (0, 0, 400, 200)) == 0


def test_turned_frame(tmp_path: Path) -> None:
    settings = StampSettings(16, FontColor.BLACK, Position.TOP_LEFT, turned=True)

    image = stamped(tmp_path, LINES, settings)

    assert dark(image, (200, 100, 400, 200)) > dark(image, (0, 0, 200, 100))


# -------------------------------------------------------------------- tile


def tile(size: TileSize, width: int = 320, height: int = 160) -> Tile:
    return Tile(Image.new("RGB", (width, height), "white"), size, None, None, LIGHT)


def test_tile_has_the_lines() -> None:
    wide = tile(TileSize.WIDE)

    source = info_source(["14 July 2024", "Paris, France", "A day by the river"])
    source.draw(wide)

    assert source.key == TILE_KEY
    for top in (20, 60, 100):  # three lines one below the other
        assert dark(wide.image, (10, top, 310, top + 40)) > 0


def test_tile_centers_few_lines() -> None:
    large = tile(TileSize.LARGE, 320, 320)

    draw_tile(large, ["14 July 2024"])

    assert dark(large.image, (10, 10, 310, 100)) < 100  # the card's border only
    assert dark(large.image, (10, 100, 310, 220)) > 100


def test_tile_without_lines_draws_nothing() -> None:
    wide = tile(TileSize.WIDE)

    info_source([]).draw(wide)

    assert dark(wide.image, (0, 0, 320, 160)) == 0
