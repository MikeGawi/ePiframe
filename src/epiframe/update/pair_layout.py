"""Where the two photos of a pair (``photo_pairs``) are on the display: the
shape of the pair and the edges of the photo info stamp of each photo."""

from dataclasses import dataclass, replace

from epiframe.display.options import PairGap
from epiframe.processing.imagemagick import PAIR_GAP, ROTATIONS, ConvertSettings
from epiframe.processing.orientation import Position, SafeMargins

FULL_TURN = 360


@dataclass(frozen=True)
class Shape:
    """How the photos are paired: of which shape, one above the other or side by
    side, the conversion of each half and the gap between them."""

    portrait: bool
    stacked: bool
    half: ConvertSettings
    gap: int


def pair_shape(settings: ConvertSettings) -> Shape:
    """The shape of the pairs for the conversion ``settings`` (the visible area
    of the display as the viewer sees it)."""
    left, top, right, bottom = settings.margins.bounds(
        (settings.width, settings.height)
    )
    width, height = right - left, bottom - top
    if settings.rotation in ROTATIONS:
        width, height = height, width
    stacked = height > width
    gap = max(round(max(width, height) * PAIR_GAP / 100), 1)
    if settings.pair_gap == PairGap.NONE:
        gap = 0
    half = (
        (width, max((height - gap) // 2, 1))
        if stacked
        else (max((width - gap) // 2, 1), height)
    )
    converted = replace(
        settings,
        width=half[0],
        height=half[1],
        rotation=0,
        margins=SafeMargins(),
        enhance=True,  # scaled with a good filter: converted once more
    )
    return Shape(portrait=not stacked, stacked=stacked, half=converted, gap=gap)


def stamp_margins(
    settings: ConvertSettings, margins: SafeMargins
) -> tuple[SafeMargins, SafeMargins]:
    """The ``margins`` of the photo info stamp (the viewer's view) of each photo
    of a pair converted with ``settings``: its half of the visible area along
    the pair, the edges across it as for one photo (so it stays in line with
    the weather stamp)."""
    shape = pair_shape(settings)
    size = (settings.width, settings.height)
    if settings.rotation in ROTATIONS:
        size = (settings.height, settings.width)
    upright = settings.margins.stored((FULL_TURN - settings.rotation) % FULL_TURN)
    left, top, right, bottom = upright.bounds(size)
    width, height = size
    half = shape.half
    if shape.stacked:
        lower = max(margins.bottom, height - top - half.height)
        upper = max(margins.top, bottom - half.height)
        return replace(margins, bottom=lower), replace(margins, top=upper)
    near = max(margins.right, width - left - half.width)
    far = max(margins.left, right - half.width)
    return replace(margins, right=near), replace(margins, left=far)


def clear_of_weather(
    halves: tuple[SafeMargins, SafeMargins],
    *,
    stacked: bool,
    corners: tuple[Position, Position],
    room: int,
) -> tuple[SafeMargins, SafeMargins]:
    """The ``halves`` (:func:`stamp_margins`) with the ``room`` of the weather
    stamp left out of the photo next to it: side by side, the photo info in the
    same row (``corners``: of the weather and of the info) would run into it."""
    weather, info = corners
    if stacked or weather.bottom != info.bottom:
        return halves
    first, second = halves
    if weather.right:
        return first, replace(second, right=second.right + room)
    return replace(first, left=first.left + room), second
