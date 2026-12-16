"""The look of the tiles: a theme in the colors the display can show.

One theme for all tiles (``[Display] tile_theme``), overridable per tile on the
*Tiles* page:

- ``light``: a white card with a black border and black text;
- ``dark``: a black card with white text;
- ``clear``: no card, white text outlined in black, right on the photo.

The colors come from the display's palette (``epaper_color``): the accent is
the third ink of a red or yellow panel, a gray on a 4-gray one, red on the
color ones and on HDMI, black on a black and white panel; the second text
(``muted``: dates, units) is gray only where the display has grays. Tiles are
not dithered, so a color the display can't show would become a blot.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from epiframe.display.options import ColorMode, DisplayType

Color = tuple[int, int, int]

WHITE: Color = (255, 255, 255)
BLACK: Color = (0, 0, 0)
RED: Color = (255, 0, 0)
YELLOW: Color = (255, 255, 0)
DARK_GRAY: Color = (85, 85, 85)  # the grays of a 4-gray e-Paper
LIGHT_GRAY: Color = (170, 170, 170)
SCREEN_RED: Color = (200, 30, 30)  # HDMI: a softer red
READABLE = 100  # the smallest difference of brightness for text on a color


class ThemeName(StrEnum):
    LIGHT = "light"
    DARK = "dark"
    CLEAR = "clear"

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]


class Ink(StrEnum):
    """The colors of a theme to draw with."""

    TEXT = "text"
    MUTED = "muted"  # second text: dates, units
    ACCENT = "accent"  # what stands out: today, a warning


class Settings(Protocol):
    def get(self, name: str) -> str: ...


@dataclass(frozen=True)
class Palette:
    """The colors of the display apart from black and white."""

    accent: Color
    grays: tuple[Color, Color] | None  # dark, light; None: no grays

    @classmethod
    def from_config(cls, config: Settings) -> "Palette":
        if DisplayType.is_hdmi(config.get("display_type")):
            return SCREEN
        return PALETTES.get(config.get("epaper_color").lower(), SCREEN)


SCREEN = Palette(SCREEN_RED, (DARK_GRAY, LIGHT_GRAY))
PALETTES = {
    ColorMode.BW.lower(): Palette(BLACK, None),
    ColorMode.BWR.lower(): Palette(RED, None),
    ColorMode.BWY.lower(): Palette(YELLOW, None),
    ColorMode.GRAY4.lower(): Palette(DARK_GRAY, (DARK_GRAY, LIGHT_GRAY)),
    ColorMode.C4.lower(): Palette(RED, None),
    ColorMode.C7.lower(): Palette(RED, None),
}


def brightness(color: Color) -> float:
    red, green, blue = color
    return 0.299 * red + 0.587 * green + 0.114 * blue


def readable(color: Color, background: Color) -> bool:
    """Whether text of ``color`` can be read on ``background``."""
    return abs(brightness(color) - brightness(background)) >= READABLE


def text_on(background: Color) -> Color:
    """Black or white, the one that reads better on ``background``."""
    return BLACK if brightness(background) >= 128 else WHITE


@dataclass(frozen=True)
class Theme:
    name: ThemeName
    text: Color
    muted: Color
    accent: Color
    background: Color | None  # the card; None: no card (clear)
    outline: Color | None  # around the text (clear) or the card (light)

    @classmethod
    def make(cls, name: ThemeName, palette: Palette) -> "Theme":
        dark, light = palette.grays or (BLACK, WHITE)
        accent = palette.accent
        if name is ThemeName.LIGHT:
            return cls(name, BLACK, dark, accent, WHITE, BLACK)
        if name is ThemeName.DARK:
            return cls(name, WHITE, light, accent, BLACK, None)
        # on the photo a gray outlined text is hard to read: the second text is white
        return cls(name, WHITE, WHITE, accent, None, BLACK)

    @classmethod
    def from_config(cls, config: Settings, name: ThemeName | None = None) -> "Theme":
        """The theme ``name``, else the one of ``tile_theme``."""
        chosen = name or ThemeName(config.get("tile_theme") or ThemeName.LIGHT)
        return cls.make(chosen, Palette.from_config(config))

    @property
    def ground(self) -> Color:
        """What the text is on: the card, or the outline of clear text."""
        return self.background or self.outline or BLACK

    def ink(self, ink: Ink) -> Color:
        """The color of ``ink``; an accent that can't be read on the card (yellow
        on white, red on black) is the text color."""
        color = {Ink.TEXT: self.text, Ink.MUTED: self.muted}.get(ink, self.accent)
        return color if readable(color, self.ground) else self.text


LIGHT = Theme.make(ThemeName.LIGHT, Palette(BLACK, None))  # black and white
