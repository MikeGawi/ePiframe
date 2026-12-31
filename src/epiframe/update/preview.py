"""The preview of the frame for other displays.

The photo is converted the way the frame converts it (ImageMagick, the plugins,
the tiles, the weather and the photo info stamps) with the display settings of a
:class:`Target` put over the configuration (nothing is saved): its type, size and
colors, no safe margins (they belong to the panel of the frame). The colors are
then reduced to the palette of the panel the way its driver reduces them and the
picture is turned the way the viewer sees it. The weather is a sample (no request
for every display). The tiles layout stays as saved: a tile that doesn't fit the
grid of a smaller display is left out (:meth:`PreviewPipeline.problems`), as the
frame with that display would leave it out.

*Plugins → Preview* in the WebUI and ``epiframe preview`` show it.
"""

import io
import shutil
import tempfile
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from epiframe.config.property import ConfigError, ValueSource
from epiframe.display import models
from epiframe.display.base import Capability
from epiframe.display.options import ColorMode, DisplayType
from epiframe.display.pattern import BARS, bars_of
from epiframe.photos import stamp as info_stamp
from epiframe.photos.info import PhotoInfo, info_file
from epiframe.plugins.base import Plugin
from epiframe.processing.imagemagick import ImageMagick
from epiframe.processing.orientation import SAFE_MARGIN_ENTRIES, Orientation
from epiframe.tiles.compose import FrameTiles
from epiframe.tiles.layout import LAYOUT_FILE, read_layout
from epiframe.tiles.preview import SAMPLE_INFO, SAMPLE_WEATHER
from epiframe.tiles.sources import tile_sources
from epiframe.update import UpdateError
from epiframe.update.fetch import Originals
from epiframe.update.pipeline import Pipeline, Plugins
from epiframe.weather.openweather import Weather

FRAME_KEY = "frame"  # the display of the frame itself
HDMI_SIZE = (1280, 720)
HDMI_KEY = f"hdmi/{HDMI_SIZE[0]}x{HDMI_SIZE[1]}"
# shown when no display is chosen: the frame and one of each kind of panel
DEFAULT_KEYS = (
    FRAME_KEY,
    "epd7in5_V2/800x480/BW",
    "epd7in5_V2/800x480/4 grays",
    "epd7in5b_V2/800x480/BW+Red",
    "epd7in3f/800x480/7 colors",
    "epd4in2_V2/400x300/BW",
    "epd2in13_V4/250x122/BW",
    HDMI_KEY,
)
SAMPLE_SIZE = (1600, 1067)  # a photo of a usual camera, 3:2
SKY, HAZE = (80, 130, 200), (240, 200, 150)  # of the sample: the top, the horizon
STAMPS_OFF = {"show_weather": "0", "show_photo_info": "0"}  # only one plugin

_lock = threading.Lock()  # one conversion at a time: the Pi Zero has 512 MB


@dataclass(frozen=True)
class Target:
    """A display of the preview: the settings put over the configuration."""

    key: str
    label: str
    values: Mapping[str, str] = field(default_factory=dict)


def targets() -> list[Target]:
    """The displays of the preview: the frame, every model (a panel with the
    4-gray mode also in it), HDMI."""
    found = [Target(FRAME_KEY, "This frame (its settings)")]
    for model in models.MODELS:
        found.append(_of_model(model))
        if Capability.GRAY4 in model.extra:
            found.append(_of_model(replace(model, color=ColorMode.GRAY4)))
    width, height = HDMI_SIZE
    hdmi = {"display_type": DisplayType.HDMI.value} | _size(width, height)
    found.append(Target(HDMI_KEY, f"HDMI, {width}x{height}", hdmi))
    return found


def _of_model(model: models.Model) -> Target:
    values = {
        "display_type": DisplayType.SPI.value,
        "epaper_type": model.maker.value,
        "display": model.driver,
        "epaper_color": model.color.value,
    }
    label = f"{model.maker.value} {model.label}"
    return Target(model.key, label, values | _size(*model.size))


def _size(width: int, height: int) -> dict[str, str]:
    margins = dict.fromkeys(SAFE_MARGIN_ENTRIES, "0")
    return {"image_width": str(width), "image_height": str(height)} | margins


def find(keys: list[str]) -> list[Target]:
    """The targets of ``keys`` in the order of :func:`targets` (unknown keys are
    left out; none: :data:`DEFAULT_KEYS`)."""
    wanted = set(keys or DEFAULT_KEYS)
    return [target for target in targets() if target.key in wanted]


def unknown(keys: list[str]) -> list[str]:
    """The ``keys`` that name no target."""
    known = {target.key for target in targets()}
    return [key for key in keys if key not in known]


def file_name(target: Target) -> str:
    """The PNG file of the preview of ``target``: ``epd7in5_V2-800x480-BW.png``."""
    name = "".join(char if char.isalnum() else "-" for char in target.key)
    return f"preview-{name.replace('--', '-')}.png"


class Overlaid:
    """``config`` with ``values`` put over it (nothing is saved)."""

    def __init__(self, config: ValueSource, values: Mapping[str, str]) -> None:
        self.config = config
        self.values = dict(values)

    def get(self, name: str) -> str:
        return self.values[name] if name in self.values else self.config.get(name)

    def getint(self, name: str) -> int:
        if name not in self.values:
            return self.config.getint(name)
        try:
            return int(self.values[name])
        except ValueError:
            raise ConfigError(f"Error parsing {name} configuration entry") from None


class OnePlugin:
    """Of ``plugins`` only the plugin in ``folder``."""

    def __init__(self, plugins: Plugins, folder: str) -> None:
        self.plugins = plugins
        self.folder = folder

    @property
    def directory(self) -> Path:
        return self.plugins.directory

    def with_hook(self, hook: str) -> list[Plugin]:
        return [
            plugin
            for plugin in self.plugins.with_hook(hook)
            if plugin.folder == self.folder
        ]


class PreviewPipeline(Pipeline):
    """The conversion of the frame with the sample weather; the tiles of the
    sources not offered (another plugin, a stamp turned off) are left out without
    a problem."""

    def _weather(self) -> Weather | None:
        return SAMPLE_WEATHER if bool(self.config.getint("show_weather")) else None

    def tiles(
        self, weather: Weather | None = None, info: list[str] | None = None
    ) -> FrameTiles:
        sources = tile_sources(self.config, self.plugins, weather, info)
        offered = {source.key for source in sources}
        folder = self.plugins.directory
        layout = read_layout(folder / LAYOUT_FILE)
        kept = [placement for placement in layout if placement.source in offered]
        return FrameTiles(self.config, sources, folder, kept)

    def problems(self, info: PhotoInfo | None) -> list[str]:
        """The tiles left out (not on the grid of this display) for the photo of
        ``info``."""
        shown = info_stamp.shown_info(self.config, info)
        return self.tiles(self._weather(), self._tile_lines(shown)).problems


def preview_pipeline(
    config: ValueSource, plugins: Plugins, target: Target, only: str | None = None
) -> PreviewPipeline:
    """The conversion for ``target``; ``only``: the folder of the one plugin
    shown (the other plugins and the stamps left out)."""
    values = dict(target.values) | (STAMPS_OFF if only else {})
    shown = plugins if only is None else OnePlugin(plugins, only)
    magick = ImageMagick(config.get("convert_bin_path"))
    return PreviewPipeline(Overlaid(config, values), shown, magick)


def frame_photo(config: ValueSource) -> tuple[Path | None, PhotoInfo | None]:
    """The original photo of the frame and the info of the shown photo (none:
    no photo yet)."""
    originals = Originals(config, ImageMagick(config.get("convert_bin_path")))
    target = Path(
        config.get("photo_convert_path"), config.get("photo_convert_filename")
    )
    return originals.newest(), PhotoInfo.read(info_file(target))


def write_previews(  # noqa: PLR0913 - the options of the command
    config: ValueSource,
    plugins: Plugins,
    folder: Path,
    keys: list[str],
    *,
    only: str | None = None,
    sample: bool = False,
) -> list[tuple[Path, list[str]]]:
    """Write the previews of ``keys`` into ``folder``; return the files with the
    tiles left out on them. Raise ``UpdateError``."""
    if wrong := unknown(keys):
        raise UpdateError(f"Unknown display: {', '.join(wrong)} (see --list)")
    photo, info = (None, None) if sample else frame_photo(config)
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for target in find(keys):
        pipeline = preview_pipeline(config, plugins, target, only)
        file = folder / file_name(target)
        file.write_bytes(preview_png(pipeline, photo, info))
        written.append((file, pipeline.problems(info if photo else SAMPLE_INFO)))
    return written


def preview_png(
    pipeline: PreviewPipeline, photo: Path | None, info: PhotoInfo | None
) -> bytes:
    """The PNG of the ``photo`` file with its ``info`` converted by ``pipeline``
    (``None``: the sample photo with its sample info); raise ``UpdateError``."""
    with _lock, tempfile.TemporaryDirectory(prefix="epiframe-preview-") as name:
        folder = Path(name)
        source = _source(folder, photo)
        target = folder / Path(pipeline.config.get("photo_convert_filename")).name
        shown = info if photo else SAMPLE_INFO
        pipeline.convert(source, target, None, thumbnails=False, info=shown)
        return _png(target, pipeline.config)


def _source(folder: Path, photo: Path | None) -> Path:
    """A copy of ``photo`` (the plugins edit a copy next to it), else the sample."""
    if photo is None:
        source = folder / "sample.jpg"
        sample_photo().save(source, quality=90)
        return source
    source = folder / f"original{photo.suffix}"
    shutil.copyfile(photo, source)
    return source


def _png(converted: Path, config: ValueSource) -> bytes:
    with Image.open(converted) as stored:
        image = Orientation.from_config(config).upright(stored).convert("RGB")
    palette = panel_colors(config)
    if palette:
        image = _reduced(image, palette)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def panel_colors(config: ValueSource) -> list[tuple[int, int, int]]:
    """The colors the panel of ``config`` shows (none: HDMI or the *Other*
    colors: the photo is shown as converted)."""
    color = config.get("epaper_color")
    if DisplayType.is_hdmi(config.get("display_type")) or color not in BARS:
        return []
    return [rgb for _, rgb in bars_of(models.current(config), color)]


def _reduced(image: Image.Image, colors: list[tuple[int, int, int]]) -> Image.Image:
    palette = Image.new("P", (1, 1))
    palette.putpalette([part for rgb in colors for part in rgb])
    return image.quantize(palette=palette).convert("RGB")


def sample_photo(size: tuple[int, int] = SAMPLE_SIZE) -> Image.Image:
    """A landscape for the preview without a photo: the sky, the sun, the
    mountains, a lake."""
    width, height = size
    horizon = Image.linear_gradient("L").resize(size)  # black at the top
    top, low = Image.new("RGB", size, SKY), Image.new("RGB", size, HAZE)
    image = Image.composite(low, top, horizon)
    draw = ImageDraw.Draw(image)
    sun = (width * 0.72, height * 0.28, height * 0.09)
    draw.ellipse(_circle(*sun), fill=(255, 236, 170))
    far = _ridge(width, height, 0.55, ((0.0, 0.2), (0.3, 0.0), (0.55, 0.15)))
    draw.polygon(far, fill=(110, 125, 150))
    near = _ridge(width, height, 0.68, ((0.0, 0.05), (0.2, 0.0), (0.7, 0.12)))
    draw.polygon(near, fill=(55, 85, 70))
    lake = (0, int(height * 0.74), width, height)
    draw.rectangle(lake, fill=(60, 105, 140))
    draw.rectangle((0, int(height * 0.9), width, height), fill=(80, 70, 50))
    return image.filter(ImageFilter.SMOOTH)


def _circle(x: float, y: float, radius: float) -> tuple[float, ...]:
    return (x - radius, y - radius, x + radius, y + radius)


def _ridge(
    width: int, height: int, base: float, peaks: tuple[tuple[float, float], ...]
) -> list[tuple[float, float]]:
    """A mountain ridge over the line ``base`` (a share of the height): its peaks
    at shares of the width, their heights above ``base - 0.3``."""
    top = base - 0.3
    points = [(0.0, height * base)]
    for start, depth in peaks:
        points += [(width * (start + 0.08), height * (top + depth))]
        points += [(width * (start + 0.2), height * (base - 0.05))]
    points += [(float(width), height * (top + 0.1)), (float(width), height * base)]
    return [*points, (float(width), float(height)), (0.0, float(height))]
