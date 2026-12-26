"""The weather stamp as a tile of the grid (``position`` = 4 in ``[Weather]``).

A small tile has the icon above the temperature, a wide one both side by side;
the sizes follow the tile, the look is the tile's theme (``tile_theme``; the
``font_color`` of the stamp is only for the corner).
"""

from typing import Protocol

from epiframe.tiles.compose import TileSource
from epiframe.tiles.model import Tile, TileSize
from epiframe.tiles.paint import Painter
from epiframe.weather.openweather import Weather
from epiframe.weather.stamp import ICONS, temperature_text

TILE_POSITION = 4  # the position setting: a tile instead of a corner
TILE_KEY = "epiframe.weather"  # its section in tiles.cfg (no plugin folder has a dot)
TILE_NAME = "Weather"
SIZES = [TileSize.SMALL, TileSize.WIDE]
# parts of the tile's height: the icon and the temperature
SMALL_ICON, SMALL_TEXT = 0.42, 0.26
WIDE_ICON, WIDE_TEXT = 0.55, 0.36


class Settings(Protocol):
    def get(self, name: str) -> str: ...

    def getint(self, name: str) -> int: ...


def is_tile(config: Settings) -> bool:
    """Whether the weather stamp is a tile (else in a corner)."""
    return config.getint("position") == TILE_POSITION


def weather_source(config: Settings, weather: Weather | None) -> TileSource:
    """The weather tile; without ``weather`` (it couldn't be got) it draws
    nothing."""
    units = config.get("units")

    def draw(tile: Tile) -> None:
        if weather is not None:
            draw_weather_tile(tile, weather, units)

    return TileSource(TILE_KEY, TILE_NAME, SIZES, draw)


def draw_weather_tile(tile: Tile, weather: Weather, units: str) -> None:
    paint = Painter(tile)
    paint.card()
    glyph = ICONS.get(weather.icon, "")
    text = temperature_text(weather.temperature, units, forecast=weather.forecast)
    width, height = tile.width, tile.height
    if tile.size is TileSize.WIDE:
        paint.icon((width * 0.3, height / 2), glyph, paint.scaled(WIDE_ICON))
        place, size = (width * 0.7, height / 2), paint.scaled(WIDE_TEXT)
    else:
        paint.icon((width / 2, height * 0.38), glyph, paint.scaled(SMALL_ICON))
        place, size = (width / 2, height * 0.78), paint.scaled(SMALL_TEXT)
    paint.text(place, text, size, bold=True, anchor="mm")
