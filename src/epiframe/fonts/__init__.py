"""The fonts bundled with ePiframe, for the stamps, the tiles and the plugins.

All under the SIL Open Font License 1.1 (``OFL.txt``): Noto Sans
SemiCondensed, regular and bold (Latin with the letters of all European
languages, Greek, Cyrillic), and Weather Icons (the glyphs of
:data:`epiframe.weather.stamp.ICONS`).
"""

from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

FOLDER = Path(__file__).parent
REGULAR = FOLDER / "NotoSans-SemiCondensed.ttf"
BOLD = FOLDER / "NotoSans-SemiCondensedBold.ttf"
WEATHER_ICONS = FOLDER / "weathericons-regular-webfont.ttf"
CACHED = 64  # fonts of different sizes kept loaded


@lru_cache(maxsize=CACHED)
def text_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Noto Sans SemiCondensed of ``size`` pixels."""
    return ImageFont.truetype(str(BOLD if bold else REGULAR), size)


@lru_cache(maxsize=CACHED)
def icon_font(size: int) -> ImageFont.FreeTypeFont:
    """Weather Icons of ``size`` pixels."""
    return ImageFont.truetype(str(WEATHER_ICONS), size)
