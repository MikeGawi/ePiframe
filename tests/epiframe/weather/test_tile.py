import pytest
from PIL import Image

from epiframe.tiles.model import Tile, TileSize
from epiframe.tiles.theme import BLACK, LIGHT, Palette, Theme, ThemeName
from epiframe.weather.openweather import Weather
from epiframe.weather.tile import (
    TILE_KEY,
    TILE_POSITION,
    is_tile,
    weather_source,
)

SUNNY = Weather(21.4, "01d")


class Config:
    def __init__(self, position: int = TILE_POSITION) -> None:
        self.values = {"position": str(position), "units": "metric"}

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


def tile(size: TileSize, width: int = 160, theme: Theme = LIGHT) -> Tile:
    return Tile(Image.new("RGB", (width, 160), "white"), size, None, None, theme)


def dark(image: Image.Image, box: tuple[int, int, int, int]) -> int:
    """The dark pixels of ``box``."""
    gray = image.convert("L").crop(box)
    return sum(gray.histogram()[:128])


def test_small_tile_has_the_icon_above_the_temperature() -> None:
    small = tile(TileSize.SMALL)

    weather_source(Config(), SUNNY).draw(small)

    assert dark(small.image, (0, 0, 160, 95)) > 50  # the icon
    assert dark(small.image, (0, 100, 160, 160)) > 50  # the temperature
    assert small.image.size == (160, 160)


def test_wide_tile_has_them_side_by_side() -> None:
    wide = tile(TileSize.WIDE, 320)

    weather_source(Config(), SUNNY).draw(wide)

    assert dark(wide.image, (0, 0, 160, 160)) > 50
    assert dark(wide.image, (160, 0, 320, 160)) > 50


def test_in_the_theme_of_the_tile() -> None:
    small = tile(TileSize.SMALL, theme=Theme.make(ThemeName.DARK, Palette(BLACK, None)))

    weather_source(Config(), SUNNY).draw(small)

    assert dark(small.image, (0, 0, 160, 160)) > 160 * 160 * 0.7  # a black card


def test_no_weather_draws_nothing() -> None:
    small = tile(TileSize.SMALL)

    weather_source(Config(), None).draw(small)

    assert dark(small.image, (0, 0, 160, 160)) == 0


def test_source() -> None:
    source = weather_source(Config(), SUNNY)

    assert (source.key, source.name) == (TILE_KEY, "Weather")
    assert source.sizes == [TileSize.SMALL, TileSize.WIDE]


@pytest.mark.parametrize(("position", "expected"), [(0, False), (3, False), (4, True)])
def test_is_tile(position: int, expected: bool) -> None:
    assert is_tile(Config(position)) is expected
