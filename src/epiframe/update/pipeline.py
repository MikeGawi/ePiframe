"""Converts the original photo for the display and shows it.

The conversion: plugins' ``preprocess_photo`` (on a copy of the original, turned
upright for them) and ImageMagick (turns the photo upright itself) make the clean
converted photo (``clean_`` + ``photo_convert_filename``); the overlays are put
on a copy of it: plugins' ``postprocess_photo``, the tiles, the weather stamp and
the photo info stamp (its info is kept next to the photo: :func:`info_file`).
The strips of tiles take their edges from the photo (it is fitted into the rest).
A changed
overlay needs only a new composition (:meth:`Pipeline.compose`), not a new
conversion. The original file is never changed.
The photo is shown through the :class:`~epiframe.display.controller.DisplayController`
(manual commands; the service shows the photos of its updates itself).
"""

import shutil
from dataclasses import replace
from pathlib import Path
from typing import Protocol

from epiframe.config.property import ValueSource
from epiframe.core.logs import get_logger
from epiframe.display.controller import DisplayController
from epiframe.display.options import DisplayType
from epiframe.photos import stamp as info_stamp
from epiframe.photos.info import PhotoInfo, info_file
from epiframe.photos.model import Photo
from epiframe.plugins.base import PhotoFile, Plugin
from epiframe.processing.imagemagick import (
    ConvertSettings,
    ImageMagick,
    ImageMagickError,
    Thumbnails,
)
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.area import photo_margins, rest_color
from epiframe.tiles.compose import FrameTiles
from epiframe.tiles.sources import tile_sources
from epiframe.update import UpdateError
from epiframe.update.pair_layout import clear_of_weather, pair_shape, stamp_margins
from epiframe.weather.current import current_weather
from epiframe.weather.openweather import Weather
from epiframe.weather.stamp import MARGIN, StampSettings, draw_stamp, stamp_width
from epiframe.weather.tile import is_tile

WORK_PREFIX = "pre_"  # the copy of the original edited by the plugins
CLEAN_PREFIX = "clean_"  # the converted photo without the overlays
NEW_PREFIX = "new_"  # the composition until it replaces the shown photo

log = get_logger("update")


class Plugins(Protocol):
    """The plugins of the conversion (``PluginManager``)."""

    @property
    def directory(self) -> Path: ...

    def with_hook(self, hook: str) -> list[Plugin]: ...


PROCESSING = ("preprocess_photo", "postprocess_photo")


class Pipeline:
    """Conversion and display of the configuration."""

    def __init__(
        self,
        config: ValueSource,
        plugins: Plugins,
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
    def info_file(self) -> Path:
        """The info of the photo of :attr:`target` (the photo info stamp)."""
        return info_file(self.target)

    def stored_info(self) -> PhotoInfo:
        """The info of the shown photo (empty: none)."""
        return PhotoInfo.read(self.info_file)

    def keep_info(self, info: PhotoInfo | None) -> None:
        """Keep ``info`` as the info of the photo of :attr:`target`."""
        if info is None:
            self.info_file.unlink(missing_ok=True)
        else:
            info.write(self.info_file)

    @property
    def full_info(self) -> bool:
        """Whether a processing plugin wants the whole photo info (2.7)."""
        return any(
            plugin.photo_info
            for hook in PROCESSING
            for plugin in self.plugins.with_hook(hook)
        )

    @property
    def hdmi(self) -> bool:
        return DisplayType.is_hdmi(self.config.get("display_type"))

    # -------------------------------------------------------------- the update

    def prepare(
        self, original: Path, photo: Photo | None, info: PhotoInfo | None = None
    ) -> None:
        """Make :attr:`target` from the fetched ``original`` photo (``None``: an
        upload, not of the library) with its ``info`` (kept for the overlays put
        on again)."""
        self.keep_info(info)
        if bool(self.config.getint("convert")):
            self.convert(original, self.target, photo, info=info)
            return
        # 1.x logged this and never showed the photo
        log.info(
            "Conversion disabled by the 'convert' setting: the photo is shown as is"
        )
        self.clean.unlink(missing_ok=True)  # no overlays on it
        shutil.copyfile(original, self.target)

    # -------------------------------------------------------------- conversion

    def convert(
        self,
        source: Path,
        target: Path,
        photo: Photo | None,
        thumbnails: bool = True,
        info: PhotoInfo | None = None,
    ) -> None:
        """Convert ``source`` to ``target`` with the overlays (``info``: of the
        photo info stamp), keep the clean conversion next to it; raise
        ``UpdateError`` on failure."""
        clean = clean_file(target)
        if self.plugins.with_hook("preprocess_photo"):
            self._convert_preprocessed(source, clean, photo, thumbnails, info)
        else:
            self._convert(source, clean, thumbnails)
        self.compose(clean, target, photo, info)

    def convert_plain(self, source: Path, target: Path) -> None:
        """Convert ``source`` to ``target`` for the whole display: no overlays,
        no strips of tiles, no thumbnails (an image of the temporary content)."""
        self._convert(source, target, thumbnails=False, reserved=SafeMargins())

    def compose(
        self,
        clean: Path,
        target: Path,
        photo: Photo | None,
        info: PhotoInfo | None = None,
    ) -> None:
        """Put the overlays on a copy of the ``clean`` converted photo and make it
        ``target`` (replaced at once: the display may be reading it); ``info``:
        the photo info, none for a picture that isn't a photo."""
        new = target.with_name(NEW_PREFIX + target.name)
        shutil.copyfile(clean, new)
        try:
            self._plugins("postprocess_photo", new, photo, info)
            weather = self._weather()
            shown = info_stamp.shown_info(self.config, info)
            self._tiles(new, photo, weather, self._tile_lines(shown))
            weather_stamp = None if is_tile(self.config) else weather
            if weather_stamp is not None:
                self._stamp(new, weather_stamp)
            if shown and not info_stamp.is_tile(self.config):
                self._info_stamp(new, shown, weather_stamp)
            new.replace(target)
        finally:
            new.unlink(missing_ok=True)

    def _convert_preprocessed(
        self,
        source: Path,
        target: Path,
        photo: Photo | None,
        thumbnails: bool,
        info: PhotoInfo | None,
    ) -> None:
        """Convert a copy of ``source`` edited by the plugins."""
        work = source.with_name(WORK_PREFIX + source.name)
        shutil.copyfile(source, work)
        try:
            self._auto_orient(work)
            self._plugins("preprocess_photo", work, photo, info)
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
        try:
            self.magick.convert(
                str(source),
                str(target),
                self.convert_settings()
                if reserved is None
                else ConvertSettings.from_config(self.config, self.hdmi, reserved),
                Thumbnails.from_config(self.config) if thumbnails else None,
            )
        except ImageMagickError as error:
            raise UpdateError(f"Fail! {error}") from error
        log.info("Success!")

    def convert_settings(self) -> ConvertSettings:
        """How a photo is converted now (into the photo area, the strips of tiles
        left out)."""
        return ConvertSettings.from_config(
            self.config, self.hdmi, self.tiles().reserved(), rest_color(self.config)
        )

    def _photo_file(
        self, path: Path, photo: Photo | None, info: PhotoInfo | None
    ) -> PhotoFile:
        return PhotoFile(
            path=path,
            photo=photo,
            width=self.config.getint("image_width"),
            height=self.config.getint("image_height"),
            horizontal=bool(self.config.getint("horizontal")),
            rotation=self.config.getint("rotation"),
            image_magick=self.magick,
            margins=photo_margins(self.config),
            info=info,
            area=self.photo_size(),
            config=self.config,
        )

    def photo_size(self) -> tuple[int, int]:
        """The size of the upright photo in the converted picture (the display
        without the edges the conversion leaves out of it)."""
        settings = self.convert_settings()
        left, top, right, bottom = settings.margins.bounds(
            (settings.width, settings.height)
        )
        width, height = right - left, bottom - top
        return (
            (width, height)
            if bool(self.config.getint("horizontal"))
            else (height, width)
        )

    def _plugins(
        self, hook: str, path: Path, photo: Photo | None, info: PhotoInfo | None
    ) -> None:
        verb = "Preprocessing" if hook == "preprocess_photo" else "Postprocessing"
        for plugin in self.plugins.with_hook(hook):
            log.info(f"{verb} photo by plugin '{plugin.name}'...")
            getattr(plugin, hook)(self._photo_file(path, photo, info))
            log.info("Success!")

    def tiles(
        self, weather: Weather | None = None, info: list[str] | None = None
    ) -> FrameTiles:
        """The tiles of the layout (``tiles.cfg`` in the plugins folder): of the
        plugins, of the ``weather`` and of the lines of the photo ``info``."""
        sources = tile_sources(self.config, self.plugins, weather, info)
        return FrameTiles(self.config, sources, self.plugins.directory)

    def _tiles(
        self,
        path: Path,
        photo: Photo | None,
        weather: Weather | None,
        info: list[str],
    ) -> None:
        tiles = self.tiles(weather, info)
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
            weather = current_weather(self.config)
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

    def _pair_margins(
        self, settings: StampSettings, weather: Weather | None
    ) -> tuple[SafeMargins, SafeMargins]:
        """The margins of the photo info stamp of each photo of a pair."""
        converted = self.convert_settings()
        halves = stamp_margins(converted, settings.margins)
        if weather is None:
            return halves
        own = StampSettings.from_config(self.config)
        width = stamp_width(weather, self.config.get("units"), own.font_size)
        return clear_of_weather(
            halves,
            stacked=pair_shape(converted).stacked,
            corners=(own.position, settings.position),
            room=width + 2 * MARGIN,
        )

    def _tile_lines(self, shown: PhotoInfo | None) -> list[str]:
        """The lines of the photo info tile (none: it is off or no tile)."""
        if shown is None or not info_stamp.is_tile(self.config):
            return []
        return shown.tile_lines(self.config.get("language"))

    def _info_stamp(
        self, target: Path, shown: PhotoInfo, weather: Weather | None
    ) -> None:
        """The photo info stamp in its corner; of a pair: on each photo, clear of
        the ``weather`` stamp."""
        log.info("Putting photo info stamp...")
        settings = info_stamp.stamp_settings(self.config)
        language = self.config.get("language")
        try:
            parts = [(shown, settings.margins)]
            if shown.second is not None:
                margins = self._pair_margins(settings, weather)
                parts = list(zip(shown.halves(), margins, strict=True))
            for part, edges in parts:
                info_stamp.draw_stamp(
                    str(target),
                    part.stamp_lines(language),
                    replace(settings, margins=edges),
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
