"""Photo processing with ImageMagick (the ``convert`` tool).

One ``convert`` call prepares the photo for the display: it scales it (with a
background, a blurred copy of the photo or a crop for the empty area), applies
the enhancements, reduces the colors for e-Paper (dithering presets) and writes
the thumbnails for the WebUI and Telegram.

Decoding the whole photo is expensive on a Raspberry Pi Zero (seconds, over 100 MB
for 16 megapixels): its details are read without the pixels (``-ping``), a JPEG
is decoded at a fraction of its size (``jpeg:size``) and turned upright in memory.

Commands are argument lists (never a shell string), so paths with spaces work.
Failures (exit code, missing tool, timeout) raise ``ImageMagickError``; 1.x
didn't read the error output, so a failed conversion went unnoticed.
"""

import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol, Self

from epiframe.core.logs import get_logger
from epiframe.display.options import Background, ColorMode
from epiframe.processing.orientation import SafeMargins

log = get_logger("processing")

# only the first frame of an animated GIF (or a multi-page file) is used
FIRST_FRAME = "[0]"
TIMEOUT = 600  # seconds; a big RAW photo takes minutes on a Raspberry Pi Zero
THUMBNAIL = (200, 120)
THUMBNAIL_SIZE = f"{THUMBNAIL[0]}x{THUMBNAIL[1]}"
ROTATIONS = (90, 270)
TURNED = 180  # horizontal frame mounted upside down
# EXIF orientations that need no turning ("1" = top left, "" = none)
UPRIGHT = ("", "1", "Undefined")
# ImageMagick's names of the EXIF orientations 5-8: width and height are swapped
SIDEWAYS = ("LeftTop", "RightTop", "RightBottom", "LeftBottom")

# e-Paper black & white presets (convert_option): color reduction arguments
# https://legacy.imagemagick.org/Usage/quantize/
DITHERING: dict[str, tuple[str, ...]] = {
    "1": ("-dither", "FloydSteinberg", "-remap", "pattern:gray50"),
    "2": ("-dither", "FloydSteinberg"),
    "3": ("-dither", "FloydSteinberg", "-remap", "pattern:gray50"),
    "4": ("-dither", "FloydSteinberg", "-ordered-dither", "o4x4"),
    "5": (),
    "6": ("-colors", "2", "+dither"),
}
CONVERT_OPTIONS = tuple(DITHERING)
# the same presets for 4-gray e-Paper: 4 evenly spaced grays (0, 85, 170, 255)
GRAY4_DITHERING: dict[str, tuple[str, ...]] = {
    "1": ("-dither", "FloydSteinberg", "-posterize", "4"),
    "2": ("-dither", "FloydSteinberg", "-posterize", "4"),
    "3": ("-dither", "FloydSteinberg", "-posterize", "4"),
    "4": ("-ordered-dither", "o4x4,4"),
    "5": ("+dither", "-posterize", "4"),
    "6": ("+dither", "-posterize", "4"),
}
DEFAULT_OPTION = "1"
# Writes the already reduced colors as a 1-bit / palette file. ``-type`` reduces the
# colors once more: without ``+dither`` it takes the time and the memory (a table of
# 128 MB) of a second dithering, for the same picture.
BILEVEL = ("+dither", "-type", "bilevel")
PALETTE = ("+dither", "-type", "Palette")


class ImageMagickError(RuntimeError):
    """An ImageMagick call failed."""


class Settings(Protocol):
    """Configuration values (``ConfigManager``)."""

    def get(self, name: str) -> str: ...

    def getint(self, name: str) -> int: ...


@dataclass(frozen=True)
class ConvertSettings:
    """How a photo is converted for the display."""

    width: int
    height: int
    option: str = DEFAULT_OPTION  # e-Paper black & white preset
    background: str = Background.WHITE
    invert: bool = False
    rotation: int = 0  # degrees, 0 = none
    auto_orient: bool = False  # turn the photo upright by its EXIF orientation
    auto_gamma: bool = False
    auto_level: bool = False
    normalize: bool = False
    grayscale: bool = False
    brightness: int = 0
    contrast: int = 0
    colors: int | None = None  # color limit (HDMI)
    bilevel: bool = True  # black & white e-Paper: dithered to two colors
    grays: bool = False  # 4-gray e-Paper: dithered to four grays
    margins: SafeMargins = field(
        default_factory=SafeMargins
    )  # in stored photo orientation

    @classmethod
    def from_config(cls, config: Settings, hdmi: bool) -> Self:
        flag = config.getint
        return cls(
            width=flag("image_width"),
            height=flag("image_height"),
            option=_option(config.get("convert_option")),
            background=_background(config.get("background_color")),
            invert=bool(flag("invert_colors")),
            rotation=_rotation(config),
            auto_orient=bool(flag("auto_orientation")),
            auto_gamma=bool(flag("auto_gamma")),
            auto_level=bool(flag("auto_level")),
            normalize=bool(flag("normalize")),
            grayscale=bool(flag("grayscale")),
            brightness=flag("brightness"),
            contrast=flag("contrast"),
            colors=flag("colors_num") if hdmi and config.get("colors_num") else None,
            bilevel=not hdmi and _color(config) == ColorMode.BW.lower(),
            grays=not hdmi and _color(config) == ColorMode.GRAY4.lower(),
            margins=_image_margins(config),
        )

    @property
    def size(self) -> str:
        return f"{self.width}x{self.height}"

    @property
    def fill(self) -> str:
        """Color of the empty area (none is left by a photo background or a crop)."""
        filled = self.background in (Background.PHOTO, Background.CROP)
        return Background.WHITE if filled else self.background


def _image_margins(config: Settings) -> SafeMargins:
    if not config.getint("safe_margin_image"):
        return SafeMargins()
    return SafeMargins.from_config(config).stored(_rotation(config))


def _color(config: Settings) -> str:
    return config.get("epaper_color").lower()


def _option(value: str) -> str:
    """The preset; an unknown one falls back to the default (1.x behaviour)."""
    return value if value in DITHERING else DEFAULT_OPTION


def _background(value: str) -> str:
    value = value.strip().lower()
    return value if value in Background.values() else Background.WHITE


def _rotation(config: Settings) -> int:
    if not config.getint("horizontal"):
        return config.getint("rotation")
    return TURNED if config.getint("turned") else 0


@dataclass(frozen=True)
class Thumbnails:
    """Thumbnail files of the original and of the converted photo."""

    original: str
    converted: str

    @classmethod
    def from_config(cls, config: Settings) -> Self:
        folder = config.get("photo_convert_path")
        return cls(
            os.path.join(folder, config.get("thumb_photo_download_name")),
            os.path.join(folder, config.get("thumb_photo_convert_filename")),
        )


# ----------------------------------------------------------------- arguments


def _upright(settings: ConvertSettings) -> list[str]:
    return ["-auto-orient"] if settings.auto_orient else []


def _scaling(settings: ConvertSettings, original: tuple[int, int]) -> list[str]:
    """Scaling to the display size; the empty area depends on the background."""
    width, height = settings.width, settings.height
    if settings.background == Background.CROP:
        return [
            "-resize",
            f"{settings.size}^",
            "-gravity",
            "Center",
            "-extent",
            settings.size,
        ]
    if settings.background != Background.PHOTO:
        return ["-sample", settings.size]
    # Don't use blur, it kills a Raspberry Pi Zero: sampling down and scaling up
    # blurs the photo for the background ~10x faster.
    aspect_ratio = original[0] / original[1]
    background_height = max(int(width / aspect_ratio), height)
    return [
        *("(", "-clone", "0", "-gravity", "center", "-sample", f"x{background_height}"),
        *("-scale", f"{round(aspect_ratio * 10.0, 2)}%"),
        *("-resize", f"{width}x{background_height}^", "-crop", f"{width}x+0+0"),
        *("+repage", ")", "(", "-clone", "0", "-sample", settings.size, ")"),
        *("-delete", "0", "-gravity", "center", "-compose", "over", "-composite"),
    ]


def _enhancements(settings: ConvertSettings) -> list[str]:
    flags = (
        (settings.auto_gamma, ("-auto-gamma",)),
        (settings.auto_level, ("-channel", "rgb", "-auto-level")),
        (settings.normalize, ("-normalize",)),
        (settings.grayscale, ("-colorspace", "Gray")),
    )
    arguments = [argument for wanted, flag in flags if wanted for argument in flag]
    return [
        *arguments,
        "-brightness-contrast",
        f"{settings.brightness},{settings.contrast}",
    ]


def _colors(settings: ConvertSettings) -> tuple[list[str], list[str]]:
    """Color reduction before and after the background/extent arguments."""
    negate = ["-negate"] if settings.invert else []
    if settings.bilevel:
        return [*DITHERING[settings.option], *negate], [*BILEVEL]
    if settings.grays:
        reduce = ["-colorspace", "Gray", *GRAY4_DITHERING[settings.option]]
        return [*reduce, *negate], [*PALETTE]
    colors = ["-colors", str(settings.colors)] if settings.colors else []
    return negate, colors


def _thumbnails(
    settings: ConvertSettings, thumbnails: Thumbnails | None
) -> tuple[list[str], list[str]]:
    if thumbnails is None:
        return [], []
    original = [
        *("(", "+clone", "-background", "white", "-gravity", "center"),
        *("-sample", settings.size, "-extent", settings.size),
        *("-thumbnail", THUMBNAIL_SIZE, "-write", thumbnails.original, "+delete", ")"),
    ]
    converted = [
        "(",
        "+clone",
        "-thumbnail",
        THUMBNAIL_SIZE,
        "-write",
        thumbnails.converted,
        ")",
    ]
    return original, converted


def decoding_arguments(settings: ConvertSettings, sideways: bool = False) -> list[str]:
    """``convert`` arguments before the source file: decode a JPEG at the smallest
    scale (1/2, 1/4, 1/8) that still covers the display and the thumbnail.

    Other formats ignore them. The size is the one of the stored photo:
    ``sideways`` = the EXIF orientation turns it by 90 degrees, a vertical frame
    turns it once more.
    """
    width, height = settings.width, settings.height
    if (settings.rotation in ROTATIONS) != sideways:
        width, height = height, width
    least = max(THUMBNAIL)  # whichever way the thumbnail is turned
    return ["-define", f"jpeg:size={max(width, least)}x{max(height, least)}"]


def convert_arguments(
    source: str,
    target: str,
    settings: ConvertSettings,
    original_size: tuple[int, int],
    thumbnails: Thumbnails | None = None,
) -> list[str]:
    """``convert`` arguments that turn ``source`` into ``target`` (and thumbnails).

    ``original_size`` is the size of the upright photo.
    """
    rotation = ["-rotate", str(settings.rotation)] if settings.rotation else []
    before, after = _colors(settings)
    original_thumbnail, converted_thumbnail = _thumbnails(settings, thumbnails)
    left, top, right, bottom = settings.margins.bounds(
        (settings.width, settings.height)
    )
    if right <= left or bottom <= top:
        raise ImageMagickError("Safe margins leave no visible image area")
    visible = replace(settings, width=right - left, height=bottom - top)
    canvas = (
        ["-gravity", "NorthWest", "-extent", f"{settings.size}{-left:+d}{-top:+d}"]
        if settings.margins != SafeMargins()
        else []
    )
    return [
        *(source, "-limit", "thread", "1", *_upright(settings)),
        *(*original_thumbnail, "(", "+clone"),
        *rotation,
        *_scaling(visible, original_size),
        *_enhancements(settings),
        *before,
        *("-background", settings.fill, "-gravity", "center"),
        *("-extent", visible.size, *canvas, *after, "-write", target, ")"),
        *converted_thumbnail,
        "NULL:",
    ]


# ------------------------------------------------------------------- runner


class ImageMagick:
    """ImageMagick ``convert`` tool at ``binary``."""

    def __init__(self, binary: str, timeout: float | None = TIMEOUT) -> None:
        self.binary = binary
        self.timeout = timeout

    def run(self, arguments: Sequence[str]) -> str:
        """Run the tool; return its output, raise ``ImageMagickError`` on failure."""
        command = [self.binary, *arguments]
        log.debug(" ".join(command))
        try:
            result = subprocess.run(  # noqa: S603 (no shell, fixed tool)
                command,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=self.timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ImageMagickError(str(error)) from error
        if result.returncode:
            # the tool's messages already start with its name
            name = os.path.basename(self.binary)
            message = f"{name}: exit code {result.returncode}"
            raise ImageMagickError(result.stderr.strip() or message)
        return result.stdout

    def _info(self, file: str, pattern: str, *options: str) -> str:
        """Details of ``file``, read without decoding the photo (``-ping``)."""
        arguments = ["-ping", file, *options, "-format", pattern, "info:"]
        return self.run(arguments).strip()

    def _details(self, file: str) -> tuple[int, int, str]:
        """Width, height and the orientation's name (of the first frame)."""
        text = self._info(file + FIRST_FRAME, "%w,%h,%[orientation]")
        try:
            width, height, orientation = text.split(",")
            return int(width), int(height), orientation
        except ValueError:
            raise ImageMagickError(f"Unknown size of {file}: {text!r}") from None

    def size(self, file: str) -> tuple[int, int]:
        """Width and height (of the first frame)."""
        width, height, _ = self._details(file)
        return width, height

    def image_format(self, file: str) -> str:
        """ImageMagick format name, e.g. ``JPEG`` (of the first frame)."""
        return self._info(file + FIRST_FRAME, "%m")

    def comment(self, file: str) -> str:
        """Image comment (holds the interval hot word)."""
        image_format, _, comment = self._info(file + FIRST_FRAME, "%m,%c").partition(
            ","
        )
        if comment or image_format == "JPEG":
            return comment
        # a PNG comment can be stored after the pixels, which -ping doesn't reach
        return self.run([file + FIRST_FRAME, "-format", "%c", "info:"]).strip()

    def orientation(self, file: str) -> str:
        """EXIF orientation (``""`` when there is none)."""
        return self._info(file + FIRST_FRAME, "%[EXIF:Orientation]", "-quiet")

    def auto_orient(self, file: str) -> bool:
        """Turn ``file`` upright by its EXIF orientation; ``True`` if it changed.

        An upright photo is not rewritten (1.x re-encoded it, losing quality).
        """
        if self.orientation(file) in UPRIGHT:
            return False
        self.run([file, "-auto-orient", file])
        return True

    def convert(
        self,
        source: str,
        target: str,
        settings: ConvertSettings,
        thumbnails: Thumbnails | None = None,
    ) -> None:
        """Convert ``source`` (first frame) to ``target`` for the display."""
        width, height, orientation = self._details(source)
        sideways = settings.auto_orient and orientation in SIDEWAYS
        size = (height, width) if sideways else (width, height)
        arguments = convert_arguments(
            source + FIRST_FRAME, target, settings, size, thumbnails
        )
        self.run([*decoding_arguments(settings, sideways), *arguments])
