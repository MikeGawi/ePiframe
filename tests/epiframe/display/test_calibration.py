import pytest

from epiframe.display.calibration import calibration_image
from epiframe.processing.orientation import Orientation, SafeMargins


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
    size = (100, 80)
    margins = SafeMargins(7, 11, 13, 17)
    result = calibration_image(size, orientation, margins)
    assert result.size == size
    upright = orientation.upright(result)
    left, top, right, bottom = margins.bounds(upright.size)
    assert upright.getpixel(((left + right) // 2, top)) == (0, 0, 0)
    assert upright.getpixel(((left + right) // 2, bottom - 1)) == (0, 0, 0)
    assert upright.getpixel((left, (top + bottom) // 2)) == (0, 0, 0)
    assert upright.getpixel((right - 1, (top + bottom) // 2)) == (0, 0, 0)


def test_invisible_area_rejected() -> None:
    with pytest.raises(ValueError, match="visible display area"):
        calibration_image((100, 80), Orientation(), SafeMargins(50, 0, 50, 0))
