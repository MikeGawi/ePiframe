"""Draws a message: big text on the whole screen, or a strip at the bottom of the
photo.

The whole screen is drawn on the clean converted photo (the photo shows through
the clear theme), the strip on the photo with its overlays (the tiles above it
stay): ``message_strip_rows`` rows of the grid of tiles high, at its bottom. The
message is drawn with the drawing kit of the tiles: the tile
theme in the colors of the display, the bundled fonts with the letters of all
European languages, the text as big as it fits, within the safe margins. Emoji
and other symbols the fonts don't have are left out.
"""

import unicodedata
from pathlib import Path

from PIL import Image, ImageFont

from epiframe import fonts
from epiframe.config.property import ValueSource
from epiframe.processing.orientation import Orientation, SafeMargins
from epiframe.temporary.model import Layout
from epiframe.tiles.area import photo_margins
from epiframe.tiles.compose import in_mode
from epiframe.tiles.grid import Grid, cell_setting
from epiframe.tiles.model import Tile, TileSize
from epiframe.tiles.paint import ELLIPSIS, MIN_TEXT, Painter, shorten
from epiframe.tiles.theme import Theme

STRIP = 0.3  # the height of the strip without a grid of tiles, of the display's
LARGEST = 1 / 3  # the biggest text on the whole screen, of the height
LARGEST_IN_STRIP = 0.6  # of the height of the strip
SHRINK = 0.92  # the next smaller text size tried
LEFT_OUT = {"So", "Sk", "Cs", "Co", "Cn", "Cf"}  # symbols, emoji, format marks


def clean_text(text: str) -> str:
    """``text`` in one paragraph, without the characters the fonts don't have."""
    kept = "".join(
        character
        for character in text
        if unicodedata.category(character) not in LEFT_OUT
    )
    return " ".join(kept.split())


def wrap(text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    """The lines of ``text`` no wider than ``width`` (a too long word is broken;
    a one-letter word stays with the next one: "o 18:00")."""
    lines: list[str] = []
    line = ""
    for word in _words(text):
        joined = f"{line} {word}".lstrip()
        if font.getlength(joined) <= width:
            line = joined
            continue
        if line:
            lines.append(line)
        *pieces, line = _broken(word, font, width)
        lines.extend(pieces)
    return [*lines, line] if line else lines


def _words(text: str) -> list[str]:
    """The words of ``text``, a one-letter word joined to the next one."""
    words: list[str] = []
    for word in text.split():
        single = bool(words) and len(words[-1]) == 1
        words.append(f"{words.pop()} {word}" if single else word)
    return words


def _broken(word: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    """``word`` in pieces no wider than ``width`` (one letter at least)."""
    pieces = []
    while font.getlength(word) > width and len(word) > 1:
        cut = len(word) - 1
        while cut > 1 and font.getlength(word[:cut]) > width:
            cut -= 1
        pieces.append(word[:cut])
        word = word[cut:]
    return [*pieces, word]


def fitted(
    text: str, box: tuple[int, int], largest: int
) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    """The biggest bold font (from ``largest`` down to ``MIN_TEXT``) with which
    the lines of ``text`` fit ``box`` (width, height); at the smallest the lines
    that don't fit are left out, the last one ends with "…"."""
    width, height = box
    size = max(largest, MIN_TEXT)
    while True:
        font = fonts.text_font(size, bold=True)
        lines = wrap(text, font, width)
        if _height(font, len(lines)) <= height or size == MIN_TEXT:
            break
        size = max(MIN_TEXT, int(size * SHRINK))
    fitting = max(1, height // _step(font))
    if len(lines) > fitting:
        last = shorten(lines[fitting - 1] + ELLIPSIS, font, width)
        lines = [*lines[: fitting - 1], last]
    return font, lines


def _step(font: ImageFont.FreeTypeFont) -> int:
    """The height of a line: from the ascender to the descender."""
    ascent, descent = font.getmetrics()
    return ascent + descent


def _height(font: ImageFont.FreeTypeFont, lines: int) -> int:
    return _step(font) * lines


def strip_box(
    size: tuple[int, int], margins: SafeMargins, rows: int, cell: int | None = None
) -> tuple[int, int, int, int]:
    """The strip: the bottom ``rows`` rows of the grid of tiles (of ``cell``
    pixels), across the safe area; without a grid a part of its height."""
    left, top, right, bottom = margins.bounds(size)
    grid = Grid.make(size, margins, cell)
    if not grid.rows:
        return left, bottom - round((bottom - top) * STRIP), right, bottom
    grid_bottom = grid.top + grid.rows * grid.cell
    return left, grid_bottom - min(rows, grid.rows) * grid.cell, right, grid_bottom


def draw_message(  # noqa: PLR0913 (the strip: its rows and the cell)
    image: Image.Image,
    text: str,
    layout: Layout,
    theme: Theme,
    margins: SafeMargins,
    *,
    rows: int = 1,
    cell: int | None = None,
) -> None:
    """Draw ``text`` on the upright RGB ``image`` (in place); the strip is
    ``rows`` rows of the grid of tiles of ``cell`` pixels high."""
    if layout is Layout.STRIP:
        box = strip_box(image.size, margins, rows, cell)
    else:
        box = margins.bounds(image.size)
    tile = Tile(image.crop(box), TileSize.LARGE, None, None, theme)
    paint = Painter(tile)
    if layout is Layout.STRIP:
        paint.card()
        _lines(paint, text, LARGEST_IN_STRIP)
    else:
        if theme.background is not None:
            image.paste(theme.background, (0, 0, *image.size))
            tile.image.paste(theme.background, (0, 0, *tile.image.size))
        _lines(paint, text, LARGEST)
    image.paste(tile.image, box[:2])


def _lines(paint: Painter, text: str, part: float) -> None:
    """The lines of ``text`` in the middle of the tile, as big as they fit (at
    most ``part`` of its height)."""
    left, top, right, bottom = paint.inner
    width, height = right - left, bottom - top
    font, lines = fitted(clean_text(text), (width, height), round(height * part))
    first = top + (height - _height(font, len(lines))) / 2
    for number, line in enumerate(lines):
        place = ((left + right) / 2, first + number * _step(font))
        paint.text(place, line, int(font.size), bold=True, anchor="ma")


def message_picture(
    base: Path, target: Path, text: str, layout: Layout, config: ValueSource
) -> None:
    """Save the converted ``base`` photo with the message as ``target`` (in the
    colors and the orientation of the converted file)."""
    orientation = Orientation.from_config(config)
    with Image.open(base) as stored:
        mode = stored.mode
        palette = stored.copy() if mode == "P" else None
        image = orientation.upright(stored).convert("RGB")
    theme = Theme.from_config(config)
    # the strip lies on the photo, the screen covers the whole display
    strip = layout is Layout.STRIP
    margins = photo_margins(config) if strip else SafeMargins.from_config(config)
    rows, cell = config.getint("message_strip_rows"), cell_setting(config)
    draw_message(image, text, layout, theme, margins, rows=rows, cell=cell)
    orientation.stored(in_mode(image, mode, palette)).save(target)
