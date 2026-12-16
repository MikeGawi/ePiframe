"""The weather stamp as a tile of the grid (``position`` = 4 in ``[Weather]``).

A small tile has the icon above the temperature, a wide one both side by side;
the sizes follow the tile, the colors are those of the stamp (``font_color``
with the outline in the other one).
"""

from typing import Protocol

from PIL import ImageColor, ImageDraw, ImageFont

from epiframe.tiles.compose import TileSource
from epiframe.tiles.model import Tile, TileSize
from epiframe.weather.openweather import Weather
from epiframe.weather.stamp import (
    ICONS,
    STROKE_WIDTH,
    TEXT_FONT,
    WEATHER_FONT,
    FontColor,
    temperature_text,
)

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
    units, color = config.get("units"), FontColor(config.get("font_color"))

    def draw(tile: Tile) -> None:
        if weather is not None:
            draw_weather_tile(tile, weather, units, color)

    return TileSource(TILE_KEY, TILE_NAME, SIZES, draw)


def draw_weather_tile(
    tile: Tile, weather: Weather, units: str, color: FontColor
) -> None:
    glyph = ICONS.get(weather.icon, "")
    text = temperature_text(weather.temperature, units)
    height = tile.height
    wide = tile.size is TileSize.WIDE
    icon_font = ImageFont.truetype(
        str(WEATHER_FONT), round(height * (WIDE_ICON if wide else SMALL_ICON))
    )
    text_font = ImageFont.truetype(
        str(TEXT_FONT), round(height * (WIDE_TEXT if wide else SMALL_TEXT))
    )
    draw = ImageDraw.Draw(tile.image)
    if wide:
        places = ((tile.width * 0.3, height / 2), (tile.width * 0.7, height / 2))
    else:
        places = ((tile.width / 2, height * 0.36), (tile.width / 2, height * 0.78))
    for place, value, font in zip(
        places, (glyph, text), (icon_font, text_font), strict=True
    ):
        draw.text(
            place,
            value,
            font=font,
            anchor="mm",
            fill=ImageColor.getrgb(color),
            stroke_width=STROKE_WIDTH,
            stroke_fill=ImageColor.getrgb(color.opposite),
        )
