import pytest

from epiframe.processing.imagemagick import ConvertSettings
from epiframe.processing.orientation import Position, SafeMargins
from epiframe.update.pair_layout import clear_of_weather, stamp_margins


def test_stamp_margins_side_by_side() -> None:
    margins = SafeMargins(5, 6, 7, 8)

    first, second = stamp_margins(ConvertSettings(800, 480), margins)

    # the halves are 396 wide with the gap of 8 between them
    assert first == SafeMargins(5, 6, 404, 8)
    assert second == SafeMargins(404, 6, 7, 8)


def test_stamp_margins_stacked_on_a_vertical_frame() -> None:
    # stored left = the bottom of the viewer of a frame turned by 90 degrees
    settings = ConvertSettings(800, 480, rotation=90, margins=SafeMargins(left=100))

    first, second = stamp_margins(settings, SafeMargins())

    # visible: 480 x 700 from the top, halves of 346, the gap of 7
    assert first == SafeMargins(bottom=454)
    assert second == SafeMargins(top=354)


def test_stamp_margins_keep_the_wider_margins() -> None:
    first, second = stamp_margins(
        ConvertSettings(800, 480), SafeMargins(500, 0, 450, 0)
    )

    assert first.right == 450
    assert second.left == 500


HALVES = (SafeMargins(right=404), SafeMargins(left=404))
LEFT_CLEAR = (SafeMargins(50, 0, 404), HALVES[1])
RIGHT_CLEAR = (HALVES[0], SafeMargins(404, 0, 50))


@pytest.mark.parametrize(
    ("stacked", "weather", "info", "halves"),
    [
        (
            False,
            Position.BOTTOM_LEFT,
            Position.BOTTOM_RIGHT,
            (SafeMargins(50, 0, 404), HALVES[1]),
        ),
        (
            False,
            Position.TOP_RIGHT,
            Position.TOP_LEFT,
            (HALVES[0], SafeMargins(404, 0, 50)),
        ),
        (False, Position.TOP_LEFT, Position.BOTTOM_RIGHT, HALVES),  # another row
        (True, Position.BOTTOM_LEFT, Position.BOTTOM_RIGHT, HALVES),  # full rows
    ],
)
def test_clear_of_weather(
    stacked: bool,
    weather: Position,
    info: Position,
    halves: tuple[SafeMargins, SafeMargins],
) -> None:
    corners = (weather, info)

    assert clear_of_weather(HALVES, stacked=stacked, corners=corners, room=50) == halves
