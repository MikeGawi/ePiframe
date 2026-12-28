"""Draws the weather (icon and temperature) in a corner of the converted photo."""

import math
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol, Self

from PIL import Image, ImageColor, ImageDraw

from epiframe import fonts
from epiframe.processing.orientation import Orientation, Position, SafeMargins
from epiframe.tiles.area import photo_margins
from epiframe.weather.openweather import Units, Weather, WeatherError

# the font files of ePiframe 2.0-2.3 under their old names: plugins import them
# (e.g. cryptocurrency_ePiframe: TEXT_FONT); the fonts are in epiframe.fonts now
FONTS = fonts.FOLDER
WEATHER_FONT = fonts.WEATHER_ICONS
TEXT_FONT = fonts.REGULAR

MARGIN = 10
SPACE = 5  # between the icon and the temperature
STROKE_WIDTH = 2
DEGREES = "°"
FORECAST_MARK = "~"  # before the temperature of the stored forecast (offline)

# OpenWeather icon code -> Weather Icons glyph
ICONS = {
    "01d": "",
    "01n": "",
    "02d": "",
    "02n": "",
    "03d": "",
    "03n": "",
    "04d": "",
    "04n": "",
    "09d": "",
    "09n": "",
    "10d": "",
    "10n": "",
    "11d": "",
    "11n": "",
    "13d": "",
    "13n": "",
    "50d": "",
    "50n": "",
}


class FontColor(StrEnum):
    """Color of the stamp (``font_color`` setting); the outline has the other one."""

    WHITE = "white"
    BLACK = "black"

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]

    @property
    def opposite(self) -> "FontColor":
        return FontColor.BLACK if self == FontColor.WHITE else FontColor.WHITE


class Settings(Protocol):
    def get(self, name: str) -> str: ...

    def getint(self, name: str) -> int: ...


@dataclass(frozen=True)
class StampSettings:
    font_size: int
    color: FontColor
    position: Position
    horizontal: bool = True
    rotation: int = 90  # of a vertical frame: 90 or 270
    turned: bool = False  # a horizontal frame mounted upside down

    margins: SafeMargins = field(default_factory=SafeMargins)

    @classmethod
    def from_config(cls, config: Settings) -> Self:
        return cls(
            font_size=config.getint("font"),
            color=FontColor(config.get("font_color")),
            position=Position(config.getint("position")),
            horizontal=bool(config.getint("horizontal")),
            rotation=config.getint("rotation"),
            turned=Orientation.from_config(config).turned,
            margins=photo_margins(config),
        )

    @property
    def orientation(self) -> Orientation:
        return Orientation(self.horizontal, self.turned, self.rotation)


def round_half_up(value: float) -> int:
    """Round to whole degrees, halves away from zero (0.5 -> 1, -0.5 -> -1).

    Not ``round()``: it rounds halves to the even number (20.5 -> 20). 1.x always
    rounded up (20.1 -> 21).
    """
    rounded = math.floor(abs(value) + 0.5)
    return -rounded if value < 0 else rounded


def temperature_text(temperature: float, units: str, *, forecast: bool = False) -> str:
    """E.g. ``21°C``; ``~21°C`` from the forecast."""
    degrees = round_half_up(temperature)
    mark = FORECAST_MARK if forecast else ""
    return f"{mark}{degrees}{DEGREES}{'C' if Units.is_metric(units) else 'F'}"


def _safe_position(
    position: Position,
    area: tuple[int, int, int, int],
    box: tuple[float, float, float, float],
) -> tuple[float, float] | None:
    left, top, right, bottom = area
    if min(right - left - (box[2] - box[0]), bottom - top - (box[3] - box[1])) < 0:
        return None
    return (
        right - box[2] if position.right else left - box[0],
        bottom - box[3] if position.bottom else top - box[1],
    )


def _default_position(
    image: Image.Image, width: float, settings: StampSettings
) -> tuple[float, float]:
    return (
        image.width - width - MARGIN if settings.position.right else MARGIN,
        image.height - MARGIN - settings.font_size
        if settings.position.bottom
        else MARGIN,
    )


def draw_stamp(
    path: Path | str, weather: Weather, units: str, settings: StampSettings
) -> None:
    """Draw ``weather`` on the image file at ``path`` (overwritten)."""
    try:
        glyph = ICONS[weather.icon]
    except KeyError:
        raise WeatherError(f"Unknown weather icon {weather.icon!r}") from None
    with Image.open(path) as source:
        image = settings.orientation.upright(source)
    draw = ImageDraw.Draw(image)
    icon_font = fonts.icon_font(settings.font_size)
    text_font = fonts.text_font(settings.font_size)
    text = temperature_text(weather.temperature, units, forecast=weather.forecast)
    icon_width = draw.textlength(glyph, font=icon_font)
    width = icon_width + SPACE + draw.textlength(text, font=text_font)
    x, y = _default_position(image, width, settings)
    if settings.margins != SafeMargins():
        left, top, right, bottom = settings.margins.bounds(image.size, MARGIN)
        icon_box = draw.textbbox(
            (0, 0), glyph, font=icon_font, stroke_width=STROKE_WIDTH
        )
        text_box = draw.textbbox(
            (icon_width + SPACE, 0), text, font=text_font, stroke_width=STROKE_WIDTH
        )
        box = (
            min(icon_box[0], text_box[0]),
            min(icon_box[1], text_box[1]),
            max(icon_box[2], text_box[2]),
            max(icon_box[3], text_box[3]),
        )
        position = _safe_position(settings.position, (left, top, right, bottom), box)
        if position is None:
            return
        x, y = position
    fill = ImageColor.getcolor(settings.color, image.mode)
    outline = ImageColor.getcolor(settings.color.opposite, image.mode)
    for position, value, font in (
        ((x, y), glyph, icon_font),
        ((x + icon_width + SPACE, y), text, text_font),
    ):
        draw.text(
            position,
            value,
            font=font,
            fill=fill,
            stroke_width=STROKE_WIDTH,
            stroke_fill=outline,
        )
    settings.orientation.stored(image).save(path)
