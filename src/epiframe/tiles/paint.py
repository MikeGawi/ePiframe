"""The drawing kit of the tiles: one look for all of them.

A plugin draws its tile with a :class:`Painter`::

    def draw_tile(self, tile: Tile) -> None:
        paint = Painter(tile)
        paint.card()
        left, top, right, bottom = paint.inner
        paint.fit((left, top, right, top + paint.scaled(0.3)), "Today", bold=True)
        paint.lines((left, top + paint.scaled(0.35), right, bottom), events, 16)

A picture (a cover, an icon of a service) goes in with :meth:`Painter.picture`:
ePiframe dithers it like the photo, the rest of the tile stays sharp.

The painter uses the tile's theme (the user's choice, in the colors of the
display), the bundled fonts (:mod:`epiframe.fonts`, with the letters of all
European languages) and keeps texts readable: never smaller than
:data:`MIN_TEXT` pixels, shortened with "…" when they don't fit, outlined on
the photo with the clear theme. Sizes in pixels follow the tile
(:meth:`Painter.scaled`), so one drawing fits every display.
"""

from collections.abc import Sequence

from PIL import Image, ImageDraw, ImageFont, ImageOps

from epiframe import fonts
from epiframe.tiles.model import Tile
from epiframe.tiles.theme import Color, Ink, readable, text_on

Box = tuple[int, int, int, int]
Place = tuple[float, float]

MIN_TEXT = 12  # px: the smallest text still readable on e-Paper
PADDING = 0.06  # of the shorter side of the tile
MIN_PADDING = 4
BORDER = 2  # of a light card
OUTLINE = 12  # the outline of clear text: 1 px per 12 px of the size
SPACING = 0.2  # between lines, of the size
ELLIPSIS = "…"


class Painter:
    """Draws on ``tile`` in its theme."""

    def __init__(self, tile: Tile) -> None:
        self.tile = tile
        self.theme = tile.theme
        self.draw = ImageDraw.Draw(tile.image)

    # ------------------------------------------------------------------ sizes

    @property
    def padding(self) -> int:
        """Room between the edge of the tile and its content."""
        shorter = min(self.tile.width, self.tile.height)
        return max(MIN_PADDING, round(shorter * PADDING))

    @property
    def inner(self) -> Box:
        """The tile without the padding: where the content goes."""
        padding = self.padding
        return (
            padding,
            padding,
            self.tile.width - padding,
            self.tile.height - padding,
        )

    def scaled(self, part: float) -> int:
        """``part`` of the tile's height in pixels, at least :data:`MIN_TEXT`:
        a text size that fits every display."""
        return max(MIN_TEXT, round(self.tile.height * part))

    # --------------------------------------------------------------- drawing

    def card(self) -> None:
        """The background of the tile: a rounded card (none with the clear
        theme: the photo stays visible)."""
        theme = self.theme
        if theme.background is None:
            return
        box = (0, 0, self.tile.width - 1, self.tile.height - 1)
        border = BORDER if theme.outline else 0
        self.draw.rounded_rectangle(
            box, self.padding, theme.background, theme.outline, border
        )

    def picture(self, image: Image.Image, box: Box) -> None:
        """``image`` cut to fill ``box`` (of the tile), dithered in the colors of
        the display when the photo gets them."""
        left, top, right, bottom = box
        fitted = ImageOps.fit(image.convert("RGB"), (right - left, bottom - top))
        self.tile.image.paste(fitted, (left, top))
        self.tile.pictures.append(box)

    def text(  # noqa: PLR0913 - the keyword options of the drawing kit
        self,
        place: Place,
        text: str,
        size: int,
        *,
        bold: bool = False,
        ink: Ink = Ink.TEXT,
        anchor: str = "la",
    ) -> Box:
        """Draw ``text`` at ``place`` (Pillow's ``anchor``, e.g. ``mm`` for the
        middle); return its box. ``size`` is at least :data:`MIN_TEXT`."""
        font = fonts.text_font(max(MIN_TEXT, size), bold)
        return self._text(place, text, font, self.theme.ink(ink), anchor)

    def fit(  # noqa: PLR0913 - the keyword options of the drawing kit
        self,
        box: Box,
        text: str,
        *,
        bold: bool = False,
        ink: Ink = Ink.TEXT,
        largest: int | None = None,
        center: bool = True,
    ) -> int:
        """Draw ``text`` as big as it fits in ``box`` (up to ``largest``), in the
        middle or at the left (``center=False``); shortened with "…" when it
        doesn't fit even at :data:`MIN_TEXT`. Return the size."""
        left, top, right, bottom = box
        font = self._fitting(text, right - left, bottom - top, bold, largest)
        text = shorten(text, font, right - left)
        middle = (top + bottom) / 2
        place, anchor = ((left + right) / 2, "mm") if center else (left, "lm")
        self._text((place, middle), text, font, self.theme.ink(ink), anchor)
        return int(font.size)

    def lines(
        self,
        box: Box,
        texts: Sequence[str],
        size: int,
        *,
        bold: bool = False,
        ink: Ink = Ink.TEXT,
    ) -> int:
        """Draw ``texts`` one below the other from the top of ``box``, each
        shortened to its width, as many as fit; return how many were drawn."""
        left, top, right, bottom = box
        font = fonts.text_font(max(MIN_TEXT, size), bold)
        step = round(font.size * (1 + SPACING))
        fitting = max(0, (bottom - top + step - round(font.size)) // step)
        for number, text in enumerate(texts[:fitting]):
            place = (left, top + number * step)
            line = shorten(text, font, right - left)
            self._text(place, line, font, self.theme.ink(ink), "la")
        return min(fitting, len(texts))

    def badge(
        self,
        place: Place,
        text: str,
        size: int,
        *,
        ink: Ink = Ink.ACCENT,
        anchor: str = "la",
    ) -> Box:
        """A pill with ``text`` (e.g. a count, "now"): filled with the ``ink``,
        the text in black or white; ``anchor`` as for the text. Return its box."""
        font = fonts.text_font(max(MIN_TEXT, size), bold=True)
        fill = self._fill(ink)
        left, top, right, bottom = self.draw.textbbox(place, text, font, anchor)
        side, height = round(font.size * 0.4), round(font.size * 0.15)
        pill = (
            round(left) - side,
            round(top) - height,
            round(right) + side,
            round(bottom) + height,
        )
        radius = (pill[3] - pill[1]) // 2
        self.draw.rounded_rectangle(pill, radius, fill)
        self.draw.text(place, text, text_on(fill), font, anchor)
        return pill

    def icon(self, place: Place, glyph: str, size: int, *, ink: Ink = Ink.TEXT) -> Box:
        """A Weather Icons ``glyph`` with its middle at ``place``."""
        font = fonts.icon_font(max(MIN_TEXT, size))
        return self._text(place, glyph, font, self.theme.ink(ink), "mm")

    # ---------------------------------------------------------------- helpers

    def _text(
        self,
        place: Place,
        text: str,
        font: ImageFont.FreeTypeFont,
        color: Color,
        anchor: str,
    ) -> Box:
        outline = self.theme.outline if self.theme.background is None else None
        stroke = max(1, round(font.size / OUTLINE)) if outline else 0
        self.draw.text(
            place,
            text,
            color,
            font,
            anchor,
            stroke_width=stroke,
            stroke_fill=outline,
        )
        box = self.draw.textbbox(place, text, font, anchor, stroke_width=stroke)
        return (int(box[0]), int(box[1]), int(box[2]), int(box[3]))

    @staticmethod
    def _fitting(
        text: str, width: int, height: int, bold: bool, largest: int | None
    ) -> ImageFont.FreeTypeFont:
        """The biggest font (down to :data:`MIN_TEXT`) that fits ``text``."""
        for size in range(min(largest or height, height), MIN_TEXT, -1):
            font = fonts.text_font(size, bold)
            left, top, right, bottom = font.getbbox(text, anchor="mm")
            if right - left <= width and bottom - top <= height:
                return font
        return fonts.text_font(MIN_TEXT, bold)

    def _fill(self, ink: Ink) -> Color:
        """The fill of a badge: ``ink``, or the text color where it can't be
        seen on the card (a black badge on a black card)."""
        theme = self.theme
        color = {Ink.TEXT: theme.text, Ink.MUTED: theme.muted}.get(ink, theme.accent)
        return color if readable(color, theme.ground) else theme.text


def shorten(text: str, font: ImageFont.FreeTypeFont, width: int) -> str:
    """``text``, or as much of it as fits in ``width`` with "…"."""
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + ELLIPSIS) > width:
        text = text[:-1]
    return text.rstrip() + ELLIPSIS
