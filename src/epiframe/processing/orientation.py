"""Where things drawn on the converted photo land for the person looking at the frame.

The converted photo is stored the way the panel takes it: turned by 90/270
degrees for a vertical frame (``horizontal=0``, ``rotation``) and upside down for
a horizontal frame mounted upside down (``turned``). Overlays (the weather
stamp, the status icons) are drawn on the upright photo and turned back.
"""

from dataclasses import dataclass
from enum import IntEnum
from typing import Protocol, Self

from PIL import Image


class Settings(Protocol):
    def getint(self, name: str) -> int: ...


class Position(IntEnum):
    """Corner of an overlay (``position``, ``icons_position`` settings)."""

    TOP_LEFT = 0
    TOP_RIGHT = 1
    BOTTOM_LEFT = 2
    BOTTOM_RIGHT = 3

    @classmethod
    def values(cls) -> list[int]:
        return [member.value for member in cls]

    @property
    def right(self) -> bool:
        return self in (Position.TOP_RIGHT, Position.BOTTOM_RIGHT)

    @property
    def bottom(self) -> bool:
        return self in (Position.BOTTOM_LEFT, Position.BOTTOM_RIGHT)


@dataclass(frozen=True)
class Orientation:
    """How the frame hangs."""

    horizontal: bool = True
    turned: bool = False  # a horizontal frame mounted upside down
    rotation: int = 90  # of a vertical frame: 90 or 270

    @classmethod
    def from_config(cls, config: Settings) -> Self:
        horizontal = bool(config.getint("horizontal"))
        return cls(
            horizontal=horizontal,
            turned=horizontal and bool(config.getint("turned")),
            rotation=config.getint("rotation"),
        )

    def upright(self, image: Image.Image) -> Image.Image:
        """A copy of the stored ``image`` the way the viewer sees it."""
        return self._turn(image, back=False)

    def stored(self, image: Image.Image) -> Image.Image:
        """A copy of the upright ``image`` the way it is stored."""
        return self._turn(image, back=True)

    def _turn(self, image: Image.Image, back: bool) -> Image.Image:
        if self.horizontal:
            return (
                image.transpose(Image.Transpose.ROTATE_180)
                if self.turned
                else image.copy()
            )
        turn_left = (self.rotation == 90) != back
        return image.transpose(
            Image.Transpose.ROTATE_90 if turn_left else Image.Transpose.ROTATE_270
        )


SAFE_MARGIN_ENTRIES = (
    "safe_margin_left",
    "safe_margin_top",
    "safe_margin_right",
    "safe_margin_bottom",
)


@dataclass(frozen=True)
class SafeMargins:
    """Additional overlay insets in pixels, as seen by the viewer."""

    left: int = 0
    top: int = 0
    right: int = 0
    bottom: int = 0

    @classmethod
    def from_config(cls, config: Settings) -> Self:
        return cls(*(config.getint(name) for name in SAFE_MARGIN_ENTRIES))

    def stored(self, rotation: int) -> "SafeMargins":
        """Convert viewer-side insets to the stored photo's orientation."""
        if rotation == 90:
            return SafeMargins(self.bottom, self.left, self.top, self.right)
        if rotation == 270:
            return SafeMargins(self.top, self.right, self.bottom, self.left)
        if rotation == 180:
            return SafeMargins(self.right, self.bottom, self.left, self.top)
        return self

    def bounds(
        self, size: tuple[int, int], padding: int = 0
    ) -> tuple[int, int, int, int]:
        width, height = size
        return (
            self.left + padding,
            self.top + padding,
            width - self.right - padding,
            height - self.bottom - padding,
        )


def check_safe_margins(values: list[str]) -> None:
    """Reject margins that leave no visible area in the configured orientation."""
    left, top, right, bottom, width, height, horizontal = map(int, values)
    if not horizontal:
        width, height = height, width
    if left + right >= width or top + bottom >= height:
        raise ValueError("the safe margins must leave a visible display area")
