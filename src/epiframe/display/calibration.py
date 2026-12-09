"""The pattern that shows the display safe area (``safe_margin_*`` settings).

``epiframe prepare --calibrate`` (the WebUI's *Calibrate display margins*) makes
it the converted photo, so the service shows it like a photo; the next photo
change replaces it. A border marks the edges of the safe area: when all of it
is visible in the frame, overlays and plugins drawing inside the area are too.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from epiframe.processing.imagemagick import THUMBNAIL_SIZE
from epiframe.processing.orientation import Orientation, SafeMargins

BORDER = 3  # pixels, drawn inwards from the edges of the safe area
FONT = Path(__file__).parent.parent / "weather" / "fonts" / "NotoSans-SemiCondensed.ttf"
TITLE = "Safe area"
HINT = "All four lines must be visible"


def calibration_image(
    size: tuple[int, int], orientation: Orientation, margins: SafeMargins
) -> Image.Image:
    """The pattern for a display of ``size`` (stored orientation), turned the way
    the photos are stored."""
    image = orientation.upright(Image.new("RGB", size, "white"))
    left, top, right, bottom = margins.bounds(image.size)
    if min(margins.left, margins.top, margins.right, margins.bottom) < 0:
        raise ValueError("the safe margins must not be negative")
    if min(right - left, bottom - top) <= 2 * BORDER:
        raise ValueError("the safe margins must leave a visible display area")
    draw = ImageDraw.Draw(image)
    draw.rectangle((left, top, right - 1, bottom - 1), outline="black", width=BORDER)
    _label(draw, (left, top, right, bottom), margins)
    return orientation.stored(image)


def _label(
    draw: ImageDraw.ImageDraw, area: tuple[int, int, int, int], margins: SafeMargins
) -> None:
    """The title, the margins and the hint in the middle, if they fit."""
    left, top, right, bottom = area
    text = "\n".join(
        (
            TITLE,
            f"left {margins.left}, right {margins.right}",
            f"top {margins.top}, bottom {margins.bottom}",
            HINT,
        )
    )
    for size in range(max(12, (bottom - top) // 14), 7, -2):
        font = ImageFont.truetype(str(FONT), size)
        box = draw.multiline_textbbox((0, 0), text, font=font, align="center")
        width, height = box[2] - box[0], box[3] - box[1]
        # some room around the text: it must not look like a part of the border
        if width < 0.8 * (right - left) and height < 0.8 * (bottom - top):
            x = (left + right - width) / 2 - box[0]
            y = (top + bottom - height) / 2 - box[1]
            draw.multiline_text((x, y), text, font=font, fill="black", align="center")
            return


def save_calibration(
    image: Image.Image, target: Path, thumbnail: Path | None = None
) -> None:
    """Write the pattern as the converted photo ``target`` (its format from the
    file name) and its WebUI ``thumbnail``."""
    temporary = target.with_name(f".{target.name}")  # same suffix: same format
    image.save(temporary)
    temporary.replace(target)
    if thumbnail is not None:
        small = image.copy()
        width, height = map(int, THUMBNAIL_SIZE.split("x"))
        small.thumbnail((width, height))
        small.save(thumbnail)
