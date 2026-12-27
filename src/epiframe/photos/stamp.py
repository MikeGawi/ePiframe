"""Draws the photo info (:mod:`epiframe.photos.info`) on the converted photo:
in a corner like the weather stamp, or as a tile of the grid
(``info_position`` = 4 in ``[Photo info]``).

The corner stamp has the caption above the date and the place, each line
shortened to the safe area; the tile has the date, the place and the caption
one below the other, in the tile's theme.
"""

from pathlib import Path
from typing import Protocol

from PIL import Image, ImageColor, ImageDraw, ImageFont

from epiframe import fonts
from epiframe.display.icons import Icon
from epiframe.photos.info import PhotoInfo
from epiframe.processing.orientation import Orientation, Position
from epiframe.tiles.area import photo_margins
from epiframe.tiles.compose import TileSource
from epiframe.tiles.model import Tile, TileSize
from epiframe.tiles.paint import SPACING, Painter, shorten
from epiframe.weather.stamp import (
    MARGIN,
    STROKE_WIDTH,
    FontColor,
    StampSettings,
    corner_baseline,
)

TILE_POSITION = 4  # the info_position setting: a tile instead of a corner
TILE_KEY = "epiframe.photo_info"  # its section in tiles.cfg
TILE_NAME = "Photo info"
SIZES = [TileSize.WIDE, TileSize.LARGE, TileSize.STRIP]
TILE_TEXT = 0.22  # the largest text: a part of the tile's height

# entries of the configuration check :func:`check_corner`
CORNER_CHECK_ENTRIES = (
    "show_photo_info",
    "info_position",
    "show_weather",
    "position",
    "icons_position",
    *(icon.setting for icon in Icon),
)


class Settings(Protocol):
    def get(self, name: str) -> str: ...

    def getint(self, name: str) -> int: ...


def is_on(config: Settings) -> bool:
    return bool(config.getint("show_photo_info"))


def shown_info(config: Settings, info: PhotoInfo | None) -> PhotoInfo | None:
    """What the photo info stamp shows of ``info`` (``None``: it is off)."""
    if info is None or not is_on(config):
        return None
    return info.shown(
        date=bool(config.getint("info_date")),
        place=bool(config.getint("info_place")),
        caption=bool(config.getint("info_caption")),
    )


def is_tile(config: Settings) -> bool:
    """Whether the photo info is a tile (else in a corner)."""
    return config.getint("info_position") == TILE_POSITION


def stamp_settings(config: Settings) -> StampSettings:
    return StampSettings(
        font_size=config.getint("info_font"),
        color=FontColor(config.get("info_font_color")),
        position=Position(config.getint("info_position")),
        horizontal=bool(config.getint("horizontal")),
        rotation=config.getint("rotation"),
        turned=Orientation.from_config(config).turned,
        margins=photo_margins(config),
    )


def check_corner(values: list[str]) -> None:
    """Raise ``ValueError`` when the photo info is drawn where the weather stamp
    or the status icons are (``values`` of :data:`CORNER_CHECK_ENTRIES`)."""
    on, corner, *others = values
    if on != "1" or corner == str(TILE_POSITION):
        return
    for what, other in _taken_corners(others).items():
        if corner == other:
            raise ValueError(f"the photo info is in the same corner as {what}")


def _taken_corners(values: list[str]) -> dict[str, str]:
    """The corners of the weather stamp and of the status icons that are on."""
    weather, weather_corner, icons_corner, *icons = values
    taken = {
        "the weather stamp (position in [Weather])": (weather == "1", weather_corner),
        "the status icons (icons_position in [Display])": ("1" in icons, icons_corner),
    }
    return {what: corner for what, (used, corner) in taken.items() if used}


# ------------------------------------------------------------------ corner


def draw_stamp(path: Path | str, lines: list[str], settings: StampSettings) -> None:
    """Draw ``lines`` in the corner of the image file at ``path`` (overwritten);
    nothing when they don't fit in the safe area."""
    if not lines:
        return
    with Image.open(path) as source:
        image = settings.orientation.upright(source)
    if _draw(image, lines, settings):
        settings.orientation.stored(image).save(path)


def _draw(image: Image.Image, lines: list[str], settings: StampSettings) -> bool:
    """Draw ``lines`` on the upright ``image``; ``False``: they don't fit."""
    area = settings.margins.bounds(image.size, MARGIN)
    left, _, right, _ = area
    font = fonts.text_font(settings.font_size)
    room = right - left - 2 * STROKE_WIDTH
    if room <= 0:
        return False
    text = "\n".join(shorten(line, font, room) for line in lines)
    place, options = _layout(settings.position, area, font)
    options["font"] = font
    draw = ImageDraw.Draw(image)
    _, upper, _, lower = draw.multiline_textbbox(place, text, **options)  # type: ignore[arg-type]
    _, highest, _, lowest = settings.margins.bounds(image.size)
    # the descenders of a big font may not fit below the weather's baseline
    up = round(max(lower - lowest, 0)) if settings.position.bottom else 0
    if not highest <= upper - up <= lower - up <= lowest:
        return False
    draw.multiline_text(
        (place[0], place[1] - up),
        text,
        fill=ImageColor.getcolor(settings.color, image.mode),
        stroke_fill=ImageColor.getcolor(settings.color.opposite, image.mode),
        **options,  # type: ignore[arg-type]
    )
    return True


def _layout(
    corner: Position, area: tuple[int, int, int, int], font: ImageFont.FreeTypeFont
) -> tuple[tuple[int, int], dict[str, object]]:
    """Where the text of the stamp goes in the ``area`` and how it is aligned: on
    the lines of the weather stamp (its top, its baseline in a bottom corner), so
    both stamps stand in one line."""
    left, top, right, bottom = area
    if corner.right:
        side, x, align = "r", right, "right"
    else:
        side, x, align = "l", left, "left"
    if corner.bottom:
        # the descender line of the last line: its baseline is the weather's
        descent = font.getmetrics()[1]
        end, y = "d", corner_baseline(bottom, font) + descent
    else:
        end, y = "a", top
    return (x, y), {"anchor": side + end, "align": align, "stroke_width": STROKE_WIDTH}


# -------------------------------------------------------------------- tile


def info_source(lines: list[str]) -> TileSource:
    """The photo info tile; without ``lines`` it draws nothing."""

    def draw(tile: Tile) -> None:
        if lines:
            draw_tile(tile, lines)

    return TileSource(TILE_KEY, TILE_NAME, SIZES, draw)


def draw_tile(tile: Tile, lines: list[str]) -> None:
    """``lines`` one below the other, in the middle of the tile's height."""
    paint = Painter(tile)
    paint.card()
    left, top, right, bottom = paint.inner
    fitting = (bottom - top) / (len(lines) + SPACING * (len(lines) - 1))
    size = min(paint.scaled(TILE_TEXT), int(fitting))
    block = size * (len(lines) + SPACING * (len(lines) - 1))
    start = top + max(0, round((bottom - top - block) / 2))
    paint.lines((left, start, right, bottom), lines, size)
