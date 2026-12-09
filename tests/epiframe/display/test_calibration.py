from pathlib import Path

import pytest
from PIL import Image

from epiframe.display.calibration import (
    BORDER,
    calibration_image,
    save_calibration,
)
from epiframe.processing.orientation import Orientation, SafeMargins

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)


@pytest.mark.parametrize(
    "orientation",
    [
        Orientation(),
        Orientation(turned=True),
        Orientation(horizontal=False, rotation=90),
        Orientation(horizontal=False, rotation=270),
    ],
)
def test_calibration_border(orientation: Orientation) -> None:
    size = (200, 160)
    margins = SafeMargins(7, 11, 13, 17)
    result = calibration_image(size, orientation, margins)
    assert result.size == size
    upright = orientation.upright(result)
    left, top, right, bottom = margins.bounds(upright.size)
    middle_x, middle_y = (left + right) // 2, (top + bottom) // 2
    # the border: its outer line on the edge of the safe area, nothing outside it
    for inside in range(BORDER):
        assert upright.getpixel((middle_x, top + inside)) == BLACK
        assert upright.getpixel((middle_x, bottom - 1 - inside)) == BLACK
        assert upright.getpixel((left + inside, middle_y)) == BLACK
        assert upright.getpixel((right - 1 - inside, middle_y)) == BLACK
    assert upright.getpixel((middle_x, top - 1)) == WHITE
    assert upright.getpixel((left - 1, middle_y)) == WHITE
    assert upright.getpixel((right, middle_y)) == WHITE
    assert upright.getpixel((middle_x, bottom)) == WHITE


def test_calibration_label() -> None:
    image = calibration_image((400, 240), Orientation(), SafeMargins(10, 10, 10, 10))
    inside = image.crop((10 + BORDER, 10 + BORDER, 390 - BORDER, 230 - BORDER))
    assert inside.convert("1").getextrema() == (0, 255)  # black text on white


def test_calibration_without_room_for_the_label() -> None:
    image = calibration_image((20, 20), Orientation(), SafeMargins(1, 1, 1, 1))
    inside = image.crop((1 + BORDER, 1 + BORDER, 19 - BORDER, 19 - BORDER))
    assert inside.convert("L").getextrema() == (255, 255)


@pytest.mark.parametrize(
    ("margins", "message"),
    [
        (SafeMargins(50, 0, 50, 0), "visible display area"),
        (SafeMargins(0, 37, 0, 37), "visible display area"),
        (SafeMargins(-1, 0, 0, 0), "must not be negative"),
    ],
)
def test_calibration_rejected(margins: SafeMargins, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        calibration_image((100, 80), Orientation(), margins)


def test_save_calibration(tmp_path: Path) -> None:
    image = calibration_image((400, 240), Orientation(), SafeMargins())
    target, thumbnail = tmp_path / "photo.bmp", tmp_path / "thumb.jpg"
    target.write_bytes(b"old photo")

    save_calibration(image, target, thumbnail)

    with Image.open(target) as saved:
        assert (saved.format, saved.size) == ("BMP", (400, 240))
    with Image.open(thumbnail) as small:
        assert (small.format, small.size) == ("JPEG", (200, 120))
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "photo.bmp",
        "thumb.jpg",
    ]


def test_save_calibration_without_thumbnail(tmp_path: Path) -> None:
    image = calibration_image((40, 30), Orientation(), SafeMargins())
    save_calibration(image, tmp_path / "photo.png")
    assert [path.name for path in tmp_path.iterdir()] == ["photo.png"]
