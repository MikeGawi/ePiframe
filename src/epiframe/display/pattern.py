"""The test pattern of the display: are its type, size and colors set right?

``epiframe prepare --pattern`` (the WebUI's *Test pattern*) makes it the converted
photo, so the service shows it like a photo; the next photo change replaces it. A
line runs along the very edges of the display (a wrong size cuts it or moves it),
the name and the settings are in the upper part, below them a bar of every color
the display is set to, with the name of the color in it.
"""

from dataclasses import dataclass
from typing import TypeAlias

from PIL import Image, ImageDraw

from epiframe import fonts
from epiframe.config.property import ValueSource
from epiframe.display import models
from epiframe.display.options import ColorMode, DisplayType
from epiframe.processing.orientation import Orientation, SafeMargins

Bar: TypeAlias = tuple[str, tuple[int, int, int]]
Box: TypeAlias = tuple[int, int, int, int]

BLACK: Bar = ("black", (0, 0, 0))
WHITE: Bar = ("white", (255, 255, 255))
RED: Bar = ("red", (255, 0, 0))
YELLOW: Bar = ("yellow", (255, 255, 0))
GREEN: Bar = ("green", (0, 255, 0))
BLUE: Bar = ("blue", (0, 0, 255))
ORANGE: Bar = ("orange", (255, 128, 0))
GRAYS: tuple[Bar, ...] = (("dark gray", (85,) * 3), ("light gray", (170,) * 3))
SCREEN = (BLACK, WHITE, RED, YELLOW, GREEN, BLUE)
BARS: dict[str, tuple[Bar, ...]] = {
    ColorMode.BW: (BLACK, WHITE),
    ColorMode.BWR: (BLACK, WHITE, RED),
    ColorMode.BWY: (BLACK, WHITE, YELLOW),
    ColorMode.GRAY4: (BLACK, *GRAYS, WHITE),
    ColorMode.C4: (BLACK, WHITE, RED, YELLOW),
    ColorMode.C7: (*SCREEN, ORANGE),
}
QUESTION = "Line at all edges? Right colors?"
LINE = 2  # pixels, the line along the edges
MIN_FONT = 8
DARK = 128  # a bar darker than this gets a white text


@dataclass(frozen=True)
class Pattern:
    """What the pattern shows."""

    name: str
    details: str
    bars: tuple[Bar, ...]

    @classmethod
    def from_config(cls, config: ValueSource) -> "Pattern":
        size = f"{config.get('image_width')}x{config.get('image_height')}"
        if DisplayType.is_hdmi(config.get("display_type")):
            return cls("HDMI", size, SCREEN)
        model, driver = models.current(config), config.get("display")
        color = config.get("epaper_color")
        name = f"{model.maker} {model.name}" if model else driver
        return cls(name, f"{driver}, {size}, {color}", bars_of(model, color))


def bars_of(model: models.Model | None, color: str) -> tuple[Bar, ...]:
    """The colors of the display ``model`` set to ``color`` (a Spectra 6 panel:
    no orange)."""
    bars = BARS.get(color, SCREEN)
    spectra = model is not None and model.spectra
    return bars[: bars.index(ORANGE)] if spectra and ORANGE in bars else bars


def pattern_image(
    pattern: Pattern, size: tuple[int, int], orientation: Orientation, safe: SafeMargins
) -> Image.Image:
    """The picture for a display of ``size`` (stored orientation), turned the way
    the photos are stored; the texts and the bars keep to the ``safe`` area."""
    image = orientation.upright(Image.new("RGB", size, "white"))
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"  # no gray edges: they would be dithered
    width, height = image.size
    draw.rectangle((0, 0, width - 1, height - 1), outline="black", width=LINE)
    padding = max(min(width, height) // 24, 2 * LINE)
    left, top, right, bottom = safe.bounds(image.size, padding)
    row = (bottom - top) // 6
    fit_text(draw, (left, top, right, top + row), pattern.name)
    fit_text(draw, (left, top + row, right, top + 2 * row), pattern.details)
    _bars(draw, (left, top + 2 * row, right, bottom - row), pattern.bars)
    fit_text(draw, (left, bottom - row, right, bottom), QUESTION)
    return orientation.stored(image)


def _bars(draw: ImageDraw.ImageDraw, box: Box, bars: tuple[Bar, ...]) -> None:
    """One under another: the names fit on narrow displays too."""
    left, top, right, bottom = box
    height = (bottom - top) / len(bars)
    if height <= LINE or right - left <= LINE:
        return  # no room: a very small display with wide margins
    for index, bar in enumerate(bars):
        start, end = top + int(index * height), top + int((index + 1) * height)
        _bar(draw, (left, start, right, end), bar)


def _bar(draw: ImageDraw.ImageDraw, box: Box, bar: Bar) -> None:
    (left, top, right, bottom), (name, color) = box, bar
    draw.rectangle((left, top, right - 1, bottom - 1), fill=color, outline="black")
    brightness = color[0] * 0.3 + color[1] * 0.59 + color[2] * 0.11
    fit_text(draw, box, name, "white" if brightness < DARK else "black")


def fit_text(
    draw: ImageDraw.ImageDraw, box: Box, text: str, fill: str = "black"
) -> None:
    """``text`` in the middle of ``box``, as big as it fits (not at all if even the
    smallest font doesn't)."""
    left, top, right, bottom = box
    for size in range(max((bottom - top) * 3 // 4, 0), MIN_FONT - 1, -1):
        font = fonts.text_font(size)
        if draw.textlength(text, font=font) <= 0.95 * (right - left):
            middle = ((left + right) / 2, (top + bottom) / 2)
            draw.text(middle, text, font=font, fill=fill, anchor="mm")
            return
