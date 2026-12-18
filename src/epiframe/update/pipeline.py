"""Converts the original photo for the display and shows it.

The conversion: plugins' ``preprocess_photo`` (on a copy of the original, turned
upright for them) and ImageMagick (turns the photo upright itself) make the clean
converted photo (``clean_`` + ``photo_convert_filename``); the overlays are put
on a copy of it: plugins' ``postprocess_photo``, the tiles and the weather stamp.
The strips of tiles take their edges from the photo (it is fitted into the rest).
A changed
overlay needs only a new composition (:meth:`Pipeline.compose`), not a new
conversion. The original file is never changed.
The photo is shown through the :class:`~epiframe.display.controller.DisplayController`
(manual commands; the service shows the photos of its updates itself).
"""

import shutil
from pathlib import Path

from epiframe.config.property import ValueSource
from epiframe.core.logs import get_logger
from epiframe.display.controller import DisplayController
from epiframe.display.options import DisplayType
from epiframe.photos.model import Photo
from epiframe.plugins.base import PhotoFile
from epiframe.plugins.manager import PluginManager
from epiframe.processing.imagemagick import (
    ConvertSettings,
    ImageMagick,
    ImageMagickError,
    Thumbnails,
)
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.compose import FrameTiles
from epiframe.tiles.sources import tile_sources
from epiframe.update import UpdateError
from epiframe.weather.openweather import Weather, fetch_weather
from epiframe.weather.stamp import StampSettings, draw_stamp
from epiframe.weather.tile import is_tile

WORK_PREFIX = "pre_"  # the copy of the original edited by the plugins
CLEAN_PREFIX = "clean_"  # the converted photo without the overlays
NEW_PREFIX = "new_"  # the composition until it replaces the shown photo

log = get_logger("update")


class Pipeline:
    """Conversion and display of the configuration."""

    def __init__(
        self,
        config: ValueSource,
        plugins: PluginManager,
        magick: ImageMagick,
        display: DisplayController | None = None,
    ) -> None:
        self.config = config
        self.plugins = plugins
        self.magick = magick
        self.display = display or DisplayController(lambda: self.config)

    @property
    def target(self) -> Path:
        """The converted photo (``photo_convert_filename``)."""
        return Path(
            self.config.get("photo_convert_path"),
            self.config.get("photo_convert_filename"),
        )

    @property
    def clean(self) -> Path:
        """The clean converted photo of :attr:`target` (no overlays)."""
        return clean_file(self.target)

    @property
    def hdmi(self) -> bool:
        return DisplayType.is_hdmi(self.config.get("display_type"))

    # -------------------------------------------------------------- the update

    def prepare(self, original: Path, photo: Photo) -> None:
        """Make :attr:`target` from the fetched ``original`` photo."""
        if bool(self.config.getint("convert")):
            self.convert(original, self.target, photo)
            return
        # 1.x logged this and never showed the photo
        log.info(
            "Conversion disabled by the 'convert' setting: the photo is shown as is"
        )
        self.clean.unlink(missing_ok=True)  # no overlays on it
        shutil.copyfile(original, self.target)

    # -------------------------------------------------------------- conversion

    def convert(
        self, source: Path, target: Path, photo: Photo | None, thumbnails: bool = True
    ) -> None:
        """Convert ``source`` to ``target`` with the overlays, keep the clean
        conversion next to it; raise ``UpdateError`` on failure."""
        clean = clean_file(target)
        if self.plugins.with_hook("preprocess_photo"):
            self._convert_preprocessed(source, clean, photo, thumbnails)
        else:
            self._convert(source, clean, thumbnails)
        self.compose(clean, target, photo)

    def convert_plain(self, source: Path, target: Path) -> None:
        """Convert ``source`` to ``target`` for the whole display: no overlays,
        no strips of tiles, no thumbnails (an image of the temporary content)."""
        self._convert(source, target, thumbnails=False, reserved=SafeMargins())

    def compose(self, clean: Path, target: Path, photo: Photo | None) -> None:
        """Put the overlays on a copy of the ``clean`` converted photo and make it
        ``target`` (replaced at once: the display may be reading it)."""
        new = target.with_name(NEW_PREFIX + target.name)
        shutil.copyfile(clean, new)
        try:
            self._plugins("postprocess_photo", new, photo)
            weather = self._weather()
            self._tiles(new, photo, weather)
            if weather is not None and not is_tile(self.config):
                self._stamp(new, weather)
            new.replace(target)
        finally:
            new.unlink(missing_ok=True)

    def _convert_preprocessed(
        self, source: Path, target: Path, photo: Photo | None, thumbnails: bool
    ) -> None:
        """Convert a copy of ``source`` edited by the plugins."""
        work = source.with_name(WORK_PREFIX + source.name)
        shutil.copyfile(source, work)
        try:
            self._auto_orient(work)
            self._plugins("preprocess_photo", work, photo)
            self._convert(work, target, thumbnails)
        finally:
            work.unlink(missing_ok=True)

    def _auto_orient(self, file: Path) -> None:
        """Turn the plugins' copy upright: they may ignore the EXIF orientation."""
        if not bool(self.config.getint("auto_orientation")):
            return
        log.info("Auto-orientate the photo...")
        try:
            turned = self.magick.auto_orient(str(file))
        except ImageMagickError as error:
            # the conversion reports the broken photo too (1.x crashed here)
            log.error(f"Fail! {error}")
            return
        log.info("Success!" if turned else "Success! Already upright")

    def _convert(
        self,
        source: Path,
        target: Path,
        thumbnails: bool,
        reserved: SafeMargins | None = None,
    ) -> None:
        log.info("Processing the photo...")
        if reserved is None:
            reserved = self.tiles().reserved()
        try:
            self.magick.convert(
                str(source),
                str(target),
                ConvertSettings.from_config(self.config, self.hdmi, reserved),
                Thumbnails.from_config(self.config) if thumbnails else None,
            )
        except ImageMagickError as error:
            raise UpdateError(f"Fail! {error}") from error
        log.info("Success!")

    def _photo_file(self, path: Path, photo: Photo | None) -> PhotoFile:
        return PhotoFile(
            path=path,
            photo=photo,
            width=self.config.getint("image_width"),
            height=self.config.getint("image_height"),
            horizontal=bool(self.config.getint("horizontal")),
            rotation=self.config.getint("rotation"),
            image_magick=self.magick,
            margins=SafeMargins.from_config(self.config),
        )

    def _plugins(self, hook: str, path: Path, photo: Photo | None) -> None:
        verb = "Preprocessing" if hook == "preprocess_photo" else "Postprocessing"
        for plugin in self.plugins.with_hook(hook):
            log.info(f"{verb} photo by plugin '{plugin.name}'...")
            getattr(plugin, hook)(self._photo_file(path, photo))
            log.info("Success!")

    def tiles(self, weather: Weather | None = None) -> FrameTiles:
        """The tiles of the layout (``tiles.cfg`` in the plugins folder): of the
        plugins and of the ``weather``."""
        sources = tile_sources(self.config, self.plugins, weather)
        return FrameTiles(self.config, sources, self.plugins.directory)

    def _tiles(self, path: Path, photo: Photo | None, weather: Weather | None) -> None:
        tiles = self.tiles(weather)
        if not (tiles.placements or tiles.problems):
            return
        log.info("Drawing the tiles...")
        tiles.draw(path, photo)
        log.info("Success!")

    def _weather(self) -> Weather | None:
        """The weather for the stamp or its tile (``None``: off, or it couldn't be
        got: logged, the photo is shown anyway)."""
        if not bool(self.config.getint("show_weather")):
            return None
        log.info("Getting weather data...")
        try:
            weather = fetch_weather(
                self.config.get("apikey"),
                self.config.get("lat"),
                self.config.get("lon"),
                self.config.get("units"),
            )
        except Exception as error:
            log.error(f"Fail! {error}")
            return None
        log.info("Success!")
        return weather

    def _stamp(self, target: Path, weather: Weather) -> None:
        log.info("Putting weather stamp...")
        try:
            draw_stamp(
                str(target),
                weather,
                self.config.get("units"),
                StampSettings.from_config(self.config),
            )
        except Exception as error:
            log.error(f"Fail! {error}")
            return
        log.info("Success!")

    # ----------------------------------------------------------------- display

    def show(self, file: Path) -> None:
        """Send ``file`` to the display; raise ``UpdateError`` on failure."""
        try:
            self.display.show(file)
        except Exception as error:
            raise UpdateError(f"Error sending photo to display: {error}") from error


def clean_file(target: Path) -> Path:
    """The clean converted photo kept for the converted ``target``."""
    return target.with_name(CLEAN_PREFIX + target.name)
