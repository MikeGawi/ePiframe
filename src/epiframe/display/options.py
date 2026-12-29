"""Display options selectable in the configuration."""

from enum import StrEnum

from epiframe.config.property import ValueSource


class _Option(StrEnum):
    @classmethod
    def values(cls) -> list[str]:
        """Return the plain string values, in declaration order."""
        return [member.value for member in cls]


class ColorMode(_Option):
    """Colors of the display (``display_color`` setting), in WebUI order."""

    BW = "BW"
    BWR = "BW+Red"
    BWY = "BW+Yellow"
    GRAY4 = "4 grays"  # black, white and 2 grays (Waveshare panels with 4-gray mode)
    C4 = "4 colors"
    C7 = "7 colors"
    OTHER = "Other"


class Background(_Option):
    """Fill of the area not covered by the photo (``background_color`` setting)."""

    BLACK = "black"
    WHITE = "white"
    PHOTO = "photo"
    CROP = "crop"
    AUTO = "auto"  # crop or photo, by the shape of the photo


class PairGap(_Option):
    """The gap between two photos side by side (``pair_gap`` setting)."""

    AUTO = "auto"  # the color of the empty area (white with a photo background)
    WHITE = "white"
    BLACK = "black"
    NONE = "none"  # the photos touch


class Blur(_Option):
    """Blur of the photo background (``background_blur`` setting)."""

    LIGHT = "light"
    MEDIUM = "medium"
    STRONG = "strong"


class DisplayType(_Option):
    """Kind of the connected display (``display_type`` setting)."""

    SPI = "SPI"
    HDMI = "HDMI"

    @classmethod
    def is_hdmi(cls, value: str | None) -> bool:
        """Return whether ``value`` names the HDMI display (any letter case)."""
        return value is not None and value.lower() == cls.HDMI.lower()


class EpaperType(_Option):
    """Maker of the e-Paper display (``epaper_type`` setting)."""

    WAVESHARE = "Waveshare"
    PIMORONI = "Pimoroni"


def partial_overlays(config: ValueSource) -> bool:
    """Whether changed overlays may be shown with a partial refresh: on a black
    and white e-Paper panel (the partial refresh has no colors and no grays),
    unless ``max_partial_area`` is 0."""
    if DisplayType.is_hdmi(config.get("display_type")):
        return False
    black_and_white = config.get("epaper_color") == ColorMode.BW
    return black_and_white and config.getint("max_partial_area") > 0
