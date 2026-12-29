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
from dataclasses import astuple, dataclass, field, replace
from typing import Protocol, Self

from epiframe.core.logs import get_logger
from epiframe.display.options import Background, Blur, ColorMode, PairGap
from epiframe.processing.orientation import SafeMargins

log = get_logger("processing")

# only the first frame of an animated GIF (or a multi-page file) is used
FIRST_FRAME = "[0]"
TIMEOUT = 600  # seconds; a big RAW photo takes minutes on a Raspberry Pi Zero
THUMBNAIL = (200, 120)
THUMBNAIL_SIZE = f"{THUMBNAIL[0]}x{THUMBNAIL[1]}"
ROTATIONS = (90, 270)
# black and white e-Paper (epaper_enhance), chosen on a 7.5" panel: 1 % of the
# darkest and of the lightest pixels become black and white, then a light sharpening
STRETCH = ("-contrast-stretch", "1%x1%")
SHARPEN = ("-unsharp", "0x0.8+0.8+0.02")
AUTO_CUT = 10  # percent of the photo the automatic background may cut off
PAIR_GAP = 1  # percent of the longer side of a pair between its photos
PAIR_QUALITY = 92  # JPEG quality of the joined pair (converted once more)
# width (pixels) of the tiny copy that becomes the blurred background: less = blurrier
BLUR_WIDTHS: dict[str, int] = {Blur.LIGHT: 48, Blur.MEDIUM: 24, Blur.STRONG: 14}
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
    blur: str = Blur.MEDIUM  # of the photo background
    pair_gap: str = PairGap.AUTO  # between the two photos of a pair
    invert: bool = False
    rotation: int = 0  # degrees, 0 = none
    auto_orient: bool = False  # turn the photo upright by its EXIF orientation
    auto_gamma: bool = False
    auto_level: bool = False
    normalize: bool = False
    grayscale: bool = False
    brightness: int = 0
    contrast: int = 0
    enhance: bool = False  # black & white / 4 grays: more contrast, sharper
    colors: int | None = None  # color limit (HDMI)
    bilevel: bool = True  # black & white e-Paper: dithered to two colors
    grays: bool = False  # 4-gray e-Paper: dithered to four grays
    margins: SafeMargins = field(
        default_factory=SafeMargins
    )  # in stored photo orientation
    rest: str | None = None  # color outside the photo area (None: as ``fill``)

    @classmethod
    def from_config(
        cls,
        config: Settings,
        hdmi: bool,
        reserved: SafeMargins | None = None,
        rest: str | None = None,
    ) -> Self:
        """``reserved``: the edges outside the photo area and those the strips of
        tiles take (the viewer's view); ``rest``: their color."""
        flag = config.getint
        return cls(
            width=flag("image_width"),
            height=flag("image_height"),
            option=_option(config.get("convert_option")),
            background=_background(config.get("background_color")),
            blur=_blur(config.get("background_blur")),
            pair_gap=_pair_gap(config.get("pair_gap")),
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
            enhance=_enhance(config, hdmi),
            bilevel=_shows(config, hdmi, ColorMode.BW),
            grays=_shows(config, hdmi, ColorMode.GRAY4),
            margins=_image_margins(config, reserved),
            rest=rest,
        )

    @property
    def size(self) -> str:
        return f"{self.width}x{self.height}"

    @property
    def fill(self) -> str:
        """Color of the empty area (only a color background leaves one)."""
        colors = (Background.WHITE, Background.BLACK)
        return self.background if self.background in colors else Background.WHITE

    @property
    def gap_color(self) -> str:
        """Color of the gap between the two photos of a pair."""
        return self.fill if self.pair_gap == PairGap.AUTO else self.pair_gap


def _image_margins(config: Settings, reserved: SafeMargins | None) -> SafeMargins:
    """The edges left out of the photo (stored orientation): the safe margins
    (``safe_margin_image``) and the strips of tiles, the wider of both."""
    safe = SafeMargins()
    if config.getint("safe_margin_image"):
        safe = SafeMargins.from_config(config)
    strips = reserved or SafeMargins()
    widest = SafeMargins(*map(max, astuple(safe), astuple(strips)))
    return widest.stored(_rotation(config))


def _shows(config: Settings, hdmi: bool, *modes: ColorMode) -> bool:
    """Whether the display is an e-Paper in one of the color ``modes``."""
    color = config.get("epaper_color").lower()
    return not hdmi and color in [mode.lower() for mode in modes]


def _enhance(config: Settings, hdmi: bool) -> bool:
    gray = _shows(config, hdmi, ColorMode.BW, ColorMode.GRAY4)
    return gray and bool(config.getint("epaper_enhance"))


def _option(value: str) -> str:
    """The preset; an unknown one falls back to the default (1.x behaviour)."""
    return value if value in DITHERING else DEFAULT_OPTION


def _background(value: str) -> str:
    value = value.strip().lower()
    return value if value in Background.values() else Background.WHITE


def _pair_gap(value: str) -> str:
    value = value.strip().lower()
    return value if value in PairGap.values() else PairGap.AUTO


def _blur(value: str) -> str:
    value = value.strip().lower()
    return value if value in BLUR_WIDTHS else Blur.MEDIUM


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


def _turned(settings: ConvertSettings) -> list[str]:
    # one channel instead of three for the more exact scaling and the sharpening
    gray = ["-colorspace", "Gray"] if settings.enhance else []
    return gray + (["-rotate", str(settings.rotation)] if settings.rotation else [])


def _covering(settings: ConvertSettings, original: tuple[int, int]) -> list[str]:
    """Cut the middle of the photo with the proportions of the display (in percent:
    a JPEG is decoded smaller than ``original``)."""
    ratio = _proportions(settings, original)
    width, height = min(100 / ratio, 100), min(100 * ratio, 100)
    area = f"{width:.3f}%x{height:.3f}%+0+0"
    return ["-gravity", "center", "-crop", area, "+repage"]


def _proportions(settings: ConvertSettings, original: tuple[int, int]) -> float:
    """The photo's width / height compared with the display's: 1 = the same, more =
    the photo is wider."""
    width, height = original
    if settings.rotation in ROTATIONS:
        width, height = height, width
    return (width * settings.height) / (height * settings.width)


def background_for(settings: ConvertSettings, original: tuple[int, int]) -> str:
    """The background of the photo of the size ``original``: ``auto`` is a crop for
    a photo that loses little of its picture, else the blurred photo."""
    if settings.background != Background.AUTO:
        return settings.background
    ratio = _proportions(settings, original)
    cut = 100 - round(100 * min(ratio, 1 / ratio))
    return Background.CROP if cut <= AUTO_CUT else Background.PHOTO


def _scaling(settings: ConvertSettings, original: tuple[int, int]) -> list[str]:
    """Scaling to the display size; the empty area depends on the background."""
    background = background_for(settings, original)
    if background == Background.CROP:
        # cut first: the parts that aren't shown don't have to be scaled
        return [*_covering(settings, original), "-resize", f"{settings.size}!"]
    scaled = ["-resize" if settings.enhance else "-sample", settings.size]
    if background != Background.PHOTO:
        return scaled
    # Don't use blur, it kills a Raspberry Pi Zero: a tiny copy scaled up with a
    # smooth filter looks the same, whatever the size and the shape of the photo.
    width = BLUR_WIDTHS[settings.blur]
    tiny = f"{width}x{max(round(width * settings.height / settings.width), 1)}"
    return [
        *(*scaled, "(", "+clone", *_covering(settings, original)),
        *("-scale", f"{tiny}!", "-filter", "Spline", "-resize", f"{settings.size}!"),
        *("+filter", ")", "+swap", "-gravity", "center"),
        *("-compose", "over", "-composite"),
    ]


def _enhancements(settings: ConvertSettings) -> list[str]:
    flags = (
        (settings.auto_gamma, ("-auto-gamma",)),
        (settings.auto_level, ("-channel", "rgb", "-auto-level")),
        (settings.normalize, ("-normalize",)),
        (settings.grayscale, ("-colorspace", "Gray")),
    )
    arguments = [argument for wanted, flag in flags if wanted for argument in flag]
    stretch, sharpen = (STRETCH, SHARPEN) if settings.enhance else ((), ())
    change = f"{settings.brightness},{settings.contrast}"
    return [*arguments, *stretch, "-brightness-contrast", change, *sharpen]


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
    before, after = _colors(settings)
    original_thumbnail, converted_thumbnail = _thumbnails(settings, thumbnails)
    left, top, right, bottom = settings.margins.bounds(
        (settings.width, settings.height)
    )
    if right <= left or bottom <= top:
        raise ImageMagickError("Safe margins leave no visible image area")
    visible = replace(settings, width=right - left, height=bottom - top)
    canvas = (
        [
            *("-background", settings.rest or settings.fill, "-gravity", "NorthWest"),
            *("-extent", f"{settings.size}{-left:+d}{-top:+d}"),
        ]
        if settings.margins != SafeMargins()
        else []
    )
    return [
        *(source, "-limit", "thread", "1", *_upright(settings)),
        *(*original_thumbnail, "(", "+clone"),
        *_turned(settings),
        *_scaling(visible, original_size),
        *_enhancements(settings),
        *before,
        *("-background", settings.fill, "-gravity", "center"),
        *("-extent", visible.size, *canvas, *after, "-write", target, ")"),
        *converted_thumbnail,
        "NULL:",
    ]


def pair_arguments(
    sources: Sequence[tuple[str, tuple[int, int]]],
    target: str,
    half: ConvertSettings,
    stacked: bool,
    gap: int,
) -> list[str]:
    """``convert`` arguments that join the two ``sources`` (with their upright
    sizes) into ``target``: each fills a ``half`` of it as a whole photo fills the
    display (its background), side by side or ``stacked``, ``gap`` pixels
    between them (none: they touch)."""
    gap_size = f"{half.width}x{gap}" if stacked else f"{gap}x{half.height}"
    parts = [
        [
            *("(", source, *_upright(half), *_scaling(half, size)),
            *("-background", half.fill, "-gravity", "center"),
            *("-extent", half.size, ")"),
        ]
        for source, size in sources
    ]
    longest = max(half.width, half.height)
    return [
        *("-define", f"jpeg:size={longest}x{longest}", "-limit", "thread", "1"),
        *parts[0],
        *(("(", "-size", gap_size, f"xc:{half.gap_color}", ")") if gap else ()),
        *parts[1],
        *("-append" if stacked else "+append", "-quality", str(PAIR_QUALITY), target),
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

    def ping(self, file: str, pattern: str) -> str:
        """``pattern`` (``-format``) of the first frame of ``file``, read without
        decoding it; warnings of damaged metadata are left out."""
        return self._info(file + FIRST_FRAME, pattern, "-quiet")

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

    def upright_size(
        self, source: str, settings: ConvertSettings
    ) -> tuple[tuple[int, int], bool]:
        """The size of ``source`` upright (as the conversion turns it) and whether
        its EXIF orientation turns it sideways."""
        width, height, orientation = self._details(source)
        sideways = settings.auto_orient and orientation in SIDEWAYS
        return ((height, width) if sideways else (width, height)), sideways

    def pair(
        self,
        sources: tuple[str, str],
        target: str,
        half: ConvertSettings,
        *,
        stacked: bool,
        gap: int,
    ) -> None:
        """Join two photos into ``target`` (see :func:`pair_arguments`)."""
        sized = [
            (source + FIRST_FRAME, self.upright_size(source, half)[0])
            for source in sources
        ]
        self.run(pair_arguments(sized, target, half, stacked, gap))

    def convert(
        self,
        source: str,
        target: str,
        settings: ConvertSettings,
        thumbnails: Thumbnails | None = None,
    ) -> None:
        """Convert ``source`` (first frame) to ``target`` for the display."""
        size, sideways = self.upright_size(source, settings)
        arguments = convert_arguments(
            source + FIRST_FRAME, target, settings, size, thumbnails
        )
        self.run([*decoding_arguments(settings, sideways), *arguments])
