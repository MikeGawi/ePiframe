"""The displays ePiframe knows: one choice sets all the display settings.

``epaper_type``, ``display``, ``epaper_color``, ``image_width`` and
``image_height`` must fit together. :data:`MODELS` has their right values for
every driver of the vendor libraries (the commits pinned in ``install.sh``); the
WebUI offers them by the trade name, the diagnostics compare the settings with
them and ``docs/DISPLAYS.md`` is made from them. ``scripts/displays.py`` checks
the list against the libraries (CI). The choice isn't a setting of its own: the
five entries say which display it is (:func:`current`), so a ``config.cfg``
written by hand works as before.

The sizes are the ones of a horizontal frame: the Waveshare drivers of the panels
that are higher than wide turn the photo themselves.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

from epiframe.config.property import ValueSource
from epiframe.display.base import Capability
from epiframe.display.options import ColorMode, DisplayType, EpaperType

BW, RED, YELLOW = ColorMode.BW, ColorMode.BWR, ColorMode.BWY
C4, C7 = ColorMode.C4, ColorMode.C7
TWO_COLOR = (RED, YELLOW)  # black, white and a second ink
GRAYS, FAST, PARTIAL = Capability.GRAY4, Capability.FAST_FULL, Capability.PARTIAL

# drivers left out on purpose -> why
LEFT_OUT: Mapping[str, str] = {
    "epd3in7": "its driver has no usual display method",
    "epd4in01f": "its driver doesn't reduce the colors of a photo",
}


class Settings(ValueSource, Protocol):
    """A configuration that can be changed."""

    def set(self, name: str, value: str) -> None: ...


@dataclass(frozen=True)
class Model:
    """A display: its trade name and its settings."""

    maker: EpaperType
    name: str
    driver: str
    size: tuple[int, int]
    color: ColorMode
    extra: frozenset[Capability] = frozenset()  # besides the full refresh
    spectra: bool = False  # 6 colors: the 7 colors without orange
    tested: bool = False  # by the author on a real panel

    @property
    def key(self) -> str:
        """Its value in a form: a driver may have several sizes and colors."""
        return f"{self.driver}/{self.size_text}/{self.color}"

    @property
    def size_text(self) -> str:
        return f"{self.size[0]}x{self.size[1]}"

    @property
    def color_text(self) -> str:
        names = {BW: "black and white", RED: "black, white, red"}
        names |= {YELLOW: "black, white, yellow", C4: "black, white, red, yellow"}
        return "6 colors" if self.spectra else names.get(self.color, self.color.value)

    @property
    def label(self) -> str:
        return f"{self.name}, {self.color_text}, {self.size_text} ({self.driver})"

    @property
    def colors(self) -> tuple[ColorMode, ...]:
        """The values of ``epaper_color`` that work with it, the usual one first.
        The driver of a panel with a second ink needs both pictures."""
        if self.color in TWO_COLOR:
            return (self.color,)
        if self.color is not BW:
            return (self.color, ColorMode.OTHER, BW)
        grays = (ColorMode.GRAY4,) if GRAYS in self.extra else ()
        return (BW, ColorMode.OTHER, *grays)

    def fits(self, size: tuple[int, int]) -> bool:
        """Whether the display takes photos of ``size`` (a Waveshare driver also
        turned by 90 degrees)."""
        turned = self.maker is EpaperType.WAVESHARE and size[::-1] == self.size
        return turned or size == self.size

    def apply(self, config: Settings) -> None:
        """Set the display settings (chosen again, it keeps a color that works
        with it, e.g. 4 grays)."""
        if current(config) != self:
            config.set("epaper_color", self.color.value)
        width, height = self.size
        config.set("display_type", DisplayType.SPI.value)
        config.set("epaper_type", self.maker.value)
        config.set("display", self.driver)
        config.set("image_width", str(width))
        config.set("image_height", str(height))


def _waveshare(  # noqa: PLR0913 - the columns of the list
    name: str,
    driver: str,
    size: tuple[int, int],
    color: ColorMode = BW,
    *extra: Capability,
    spectra: bool = False,
    tested: bool = False,
) -> Model:
    maker = EpaperType.WAVESHARE
    return Model(maker, name, driver, size, color, frozenset(extra), spectra, tested)


def _inky(
    name: str, driver: str, size: tuple[int, int], color: ColorMode, spectra: bool
) -> Model:
    return Model(EpaperType.PIMORONI, name, driver, size, color, spectra=spectra)


def _inky_bw(name: str, driver: str, size: tuple[int, int]) -> list[Model]:
    """The variants of a black and white panel: only the color setting differs."""
    return [_inky(name, driver, size, color, False) for color in (BW, RED, YELLOW)]


MODELS: tuple[Model, ...] = (
    _waveshare('1.02"', "epd1in02", (128, 80), BW, PARTIAL),
    _waveshare('1.54"', "epd1in54", (200, 200)),
    _waveshare('1.54" V2', "epd1in54_V2", (200, 200), BW, PARTIAL),
    _waveshare('1.54" (B)', "epd1in54b", (200, 200), RED),
    _waveshare('1.54" (B) V2', "epd1in54b_V2", (200, 200), RED),
    _waveshare('1.54" (C)', "epd1in54c", (152, 152), YELLOW),
    _waveshare('1.64" (G)', "epd1in64g", (168, 168), C4),
    _waveshare('2.13"', "epd2in13", (250, 122)),
    _waveshare('2.13" V2', "epd2in13_V2", (250, 122), BW, PARTIAL),
    _waveshare('2.13" V3', "epd2in13_V3", (250, 122), BW, PARTIAL),
    _waveshare('2.13" V4', "epd2in13_V4", (250, 122), BW, FAST, PARTIAL),
    _waveshare('2.13" (B)', "epd2in13bc", (212, 104), RED),
    _waveshare('2.13" (B) V3', "epd2in13b_V3", (212, 104), RED),
    _waveshare('2.13" (B) V4', "epd2in13b_V4", (250, 122), RED),
    _waveshare('2.13" (C)', "epd2in13bc", (212, 104), YELLOW),
    _waveshare('2.13" (D)', "epd2in13d", (212, 104), BW, PARTIAL),
    _waveshare('2.13" (G)', "epd2in13g", (250, 122), C4),
    _waveshare('2.15" (B)', "epd2in15b", (296, 160), RED),
    _waveshare('2.15" (G)', "epd2in15g", (296, 160), C4),
    _waveshare('2.36" (G)', "epd2in36g", (296, 168), C4),
    _waveshare('2.66"', "epd2in66", (296, 152)),
    _waveshare('2.66" (B)', "epd2in66b", (296, 152), RED),
    _waveshare('2.66" (G)', "epd2in66g", (360, 184), C4),
    _waveshare('2.7"', "epd2in7", (264, 176), BW, GRAYS),
    _waveshare('2.7" V2', "epd2in7_V2", (264, 176), BW, GRAYS, FAST, PARTIAL),
    _waveshare('2.7" (B)', "epd2in7b", (264, 176), RED),
    _waveshare('2.7" (B) V2', "epd2in7b_V2", (264, 176), RED),
    _waveshare('2.9"', "epd2in9", (296, 128)),
    _waveshare('2.9" V2', "epd2in9_V2", (296, 128), BW, GRAYS, FAST, PARTIAL),
    _waveshare('2.9" V3', "epd2in9_V3", (296, 128), BW, GRAYS, FAST, PARTIAL),
    _waveshare('2.9" (B)', "epd2in9bc", (296, 128), RED),
    _waveshare('2.9" (B) V3', "epd2in9b_V3", (296, 128), RED),
    _waveshare('2.9" (B) V4', "epd2in9b_V4", (296, 128), RED, FAST, PARTIAL),
    _waveshare('2.9" (C)', "epd2in9bc", (296, 128), YELLOW),
    _waveshare('2.9" (D)', "epd2in9d", (296, 128), BW, PARTIAL),
    _waveshare('3" (G)', "epd3in0g", (400, 168), C4),
    _waveshare('3.52"', "epd3in52", (360, 240)),
    _waveshare('4.2"', "epd4in2", (400, 300), BW, GRAYS),
    _waveshare('4.2" V2', "epd4in2_V2", (400, 300), BW, GRAYS, FAST, PARTIAL),
    _waveshare('4.2" (B)', "epd4in2bc", (400, 300), RED),
    _waveshare('4.2" (B) V2', "epd4in2b_V2", (400, 300), RED),
    _waveshare('4.2" (B) V2, older revision', "epd4in2b_V2_old", (400, 300), RED),
    _waveshare('4.2" (C)', "epd4in2bc", (400, 300), YELLOW),
    _waveshare('4.26"', "epd4in26", (800, 480), BW, GRAYS, FAST, PARTIAL),
    _waveshare('4.37" (G)', "epd4in37g", (512, 368), C4),
    _waveshare('5.65" (F)', "epd5in65f", (600, 448), C7),
    _waveshare('5.79"', "epd5in79", (792, 272), BW, GRAYS, FAST, PARTIAL),
    _waveshare('5.79" (B)', "epd5in79b", (792, 272), RED),
    _waveshare('5.79" (G)', "epd5in79g", (792, 272), C4),
    _waveshare('5.83"', "epd5in83", (600, 448)),
    _waveshare('5.83" V2', "epd5in83_V2", (648, 480), BW, GRAYS, FAST, PARTIAL),
    _waveshare('5.83" (B)', "epd5in83bc", (600, 448), RED),
    _waveshare('5.83" (B) V2', "epd5in83b_V2", (648, 480), RED),
    _waveshare('5.83" (C)', "epd5in83bc", (600, 448), YELLOW),
    _waveshare('7.3" (E)', "epd7in3e", (800, 480), C7, spectra=True),
    _waveshare('7.3" (F)', "epd7in3f", (800, 480), C7, tested=True),
    _waveshare('7.3" (G)', "epd7in3g", (800, 480), C4),
    _waveshare('7.5"', "epd7in5", (640, 384)),
    _waveshare(
        '7.5" V2', "epd7in5_V2", (800, 480), BW, GRAYS, FAST, PARTIAL, tested=True
    ),
    _waveshare(
        '7.5" V2, older revision', "epd7in5_V2_old", (800, 480), BW, FAST, PARTIAL
    ),
    _waveshare('7.5" HD', "epd7in5_HD", (880, 528)),
    _waveshare('7.5" (B)', "epd7in5bc", (640, 384), RED),
    _waveshare('7.5" (B) V2', "epd7in5b_V2", (800, 480), RED, FAST),
    _waveshare('7.5" (B) V2, older revision', "epd7in5b_V2_old", (800, 480), RED),
    _waveshare('7.5" (B) HD', "epd7in5b_HD", (880, 528), RED),
    _waveshare('7.5" (C)', "epd7in5bc", (640, 384), YELLOW),
    _waveshare('13.3" (B)', "epd13in3b", (960, 680), RED, PARTIAL),
    _waveshare('13.3" (K)', "epd13in3k", (960, 680), BW, GRAYS, PARTIAL),
    *_inky_bw('Inky pHAT 2.13"', "phat", (212, 104)),
    *_inky_bw('Inky pHAT 2.13" (SSD1608)', "inky_ssd1608", (250, 122)),
    _inky('Inky pHAT 2.13" 4 colors', "inky_jd79661", (250, 122), C4, False),
    _inky('Inky Impression 4" 7 colors', "inky_uc8159", (640, 400), C7, False),
    _inky('Inky Impression 4" Spectra 6', "inky_e640", (600, 400), C7, True),
    *_inky_bw('Inky wHAT 4.2"', "what", (400, 300)),
    *_inky_bw('Inky wHAT 4.2" (SSD1683)', "inky_ssd1683", (400, 300)),
    _inky('Inky wHAT 4.2" 4 colors (JD79668)', "inky_jd79668", (400, 300), C4, False),
    _inky('Inky wHAT 4.2" 4 colors (SSD2683)', "inky_ssd2683", (400, 300), C4, False),
    _inky('Inky Impression 5.7" 7 colors', "inky_uc8159", (600, 448), C7, False),
    _inky('Inky Impression 7.3" 7 colors', "inky_ac073tc1a", (800, 480), C7, False),
    _inky('Inky Impression 7.3" Spectra 6', "inky_e673", (800, 480), C7, True),
    _inky('Inky Impression 13.3" Spectra 6', "inky_el133uf1", (1600, 1200), C7, True),
)


def find(key: str) -> Model | None:
    """The display of a :attr:`Model.key`."""
    return next((model for model in MODELS if model.key == key), None)


def of_driver(config: ValueSource) -> list[Model]:
    """The displays of the set driver (none: HDMI, or a driver not listed)."""
    if DisplayType.is_hdmi(config.get("display_type")):
        return []
    maker, driver = config.get("epaper_type").lower(), config.get("display")
    return [
        model
        for model in MODELS
        if model.maker.lower() == maker and model.driver == driver
    ]


def current(config: ValueSource) -> Model | None:
    """The display the settings describe (``None``: not one of the list, or the
    settings don't fit together). Of the variants that fit, the one with the set
    color as its own is taken."""
    size = _size(config)
    color = config.get("epaper_color")
    fitting = [
        model
        for model in of_driver(config)
        if size and model.fits(size) and color in model.colors
    ]
    return min(fitting, key=lambda model: model.color != color, default=None)


def _size(config: ValueSource) -> tuple[int, int] | None:
    width, height = config.get("image_width"), config.get("image_height")
    if width.isdecimal() and height.isdecimal():
        return int(width), int(height)
    return None  # reported by the check of the configuration


def mismatches(config: ValueSource) -> list[str]:
    """What doesn't fit the set driver: the size and the color of the photos."""
    models, size = of_driver(config), _size(config)
    if not models or size is None:
        return []
    color = config.get("epaper_color")
    fitting = _fitting(models, size)
    if fitting:
        return _color_problems(fitting, color)
    return [_size_problem(models, size), *_color_problems(models, color)]


def _fitting(models: list[Model], size: tuple[int, int]) -> list[Model]:
    return [model for model in models if model.fits(size)]


def _size_problem(models: list[Model], size: tuple[int, int]) -> str:
    sizes = _alternatives(model.size_text for model in models)
    return f"image_width and image_height are {size[0]}x{size[1]}, not {sizes}"


def _color_problems(models: list[Model], color: str) -> list[str]:
    colors = [value for model in models for value in model.colors]
    if color in colors:
        return []
    return [f"epaper_color is {color}, not {_alternatives(colors)}"]


def _alternatives(values: Iterable[str]) -> str:
    return " or ".join(dict.fromkeys(values))
