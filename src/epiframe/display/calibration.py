"""A full-resolution calibration pattern for the display safe area."""

from PIL import Image, ImageDraw

from epiframe.processing.orientation import Orientation, SafeMargins


def calibration_image(
    size: tuple[int, int], orientation: Orientation, margins: SafeMargins
) -> Image.Image:
    """Draw the border in the viewer's orientation and return a stored image."""
    image = orientation.upright(Image.new("RGB", size, "white"))
    left, top, right, bottom = margins.bounds(image.size)
    if min(margins.left, margins.top, margins.right, margins.bottom) < 0:
        raise ValueError("Safe margins must be nonnegative")
    if min(right - left, bottom - top) <= 0:
        raise ValueError("Safe margins must leave a visible display area")
    draw = ImageDraw.Draw(image)
    draw.rectangle((left, top, right - 1, bottom - 1), outline="black")
    return orientation.stored(image)
