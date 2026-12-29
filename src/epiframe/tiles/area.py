"""The photo area of the configuration (``[Display] photo_area``) for the parts
that draw on the photo: the overlays (the stamps, the status icons, the message
strip and the plugins' ``postprocess_photo``) keep inside it, as they keep inside
the safe margins of the whole display; the rest of the display has
``photo_area_color``.
"""

from dataclasses import astuple
from enum import StrEnum

from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.grid import Grid, Settings
from epiframe.tiles.model import PhotoArea
from epiframe.tiles.theme import BLACK, WHITE, Color, Palette


class AreaColor(StrEnum):
    """The color of the display outside the photo area."""

    WHITE = "white"
    BLACK = "black"
    ACCENT = "accent"  # the third color of the display (black on black and white)

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]


def photo_margins(config: Settings) -> SafeMargins:
    """The edges the overlays keep away from (the viewer's view): the safe
    margins and the display outside the photo area, the wider of both."""
    safe = SafeMargins.from_config(config)
    area = PhotoArea.from_config(config)
    if area.whole:
        return safe
    outside = Grid.from_config(config).outside(area)
    return SafeMargins(*map(max, astuple(safe), astuple(outside)))


def rest_color(config: Settings) -> str | None:
    """The color outside the photo area as ``#rrggbb`` (``None``: the photo takes
    the whole display)."""
    if PhotoArea.from_config(config).whole:
        return None
    return "#{:02x}{:02x}{:02x}".format(*area_color(config))


def area_color(config: Settings, value: str | None = None) -> Color:
    """The color ``value`` (else ``photo_area_color``) on this display."""
    if value is None:
        value = config.get("photo_area_color")
    value = value.strip().lower()
    if value == AreaColor.BLACK:
        return BLACK
    if value == AreaColor.ACCENT:
        return Palette.from_config(config).accent
    return WHITE
