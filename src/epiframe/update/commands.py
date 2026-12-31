"""Commands working on single photo files: ``test-convert``, ``test-display``,
``redisplay``, ``convert``, ``prepare --calibrate``, ``prepare --pattern``,
``prepare --welcome``, ``prepare --overlays`` and ``prepare --temporary``."""

import shutil
import tempfile
from collections.abc import Callable
from functools import partial
from pathlib import Path

from PIL import Image

from epiframe.config import paths
from epiframe.display.calibration import calibration_image, save_calibration
from epiframe.display.pattern import Pattern, pattern_image
from epiframe.display.welcome import Welcome, welcome_image
from epiframe.photos import stamp as info_stamp
from epiframe.photos.index import PhotoIndex
from epiframe.photos.info import PhotoInfo
from epiframe.processing.imagemagick import ImageMagickError, Thumbnails
from epiframe.processing.orientation import Orientation, SafeMargins
from epiframe.temporary.message import message_picture
from epiframe.temporary.model import ContentFile, Kind, Layout, picture_file
from epiframe.update import UpdateError
from epiframe.update.fetch import Originals
from epiframe.update.info import stamp_info
from epiframe.update.pipeline import Pipeline, clean_file
from epiframe.update.times import Step, StepTimes

CONVERTED_SUFFIX = ".bmp"
DrawPattern = Callable[[tuple[int, int], Orientation, SafeMargins], Image.Image]


def existing(file: Path) -> Path:
    if not file.is_file():
        raise UpdateError(f"No file: {file}!")
    return file


class FileCommands:
    """The commands for the frame of ``pipeline``."""

    def __init__(self, pipeline: Pipeline) -> None:
        self.pipeline = pipeline
        self.originals = Originals(pipeline.config, pipeline.magick)

    def test_convert(self, file: Path | None = None) -> None:
        """Convert ``file`` (default: the original photo) for the display; the
        file becomes the original photo."""
        source = existing(file) if file else self._newest_original()
        times = StepTimes()
        with times.measure(Step.GETTING):
            original = self.originals.copy(source)
        with times.measure(Step.CONVERSION):
            info = self._info(original)
            self.pipeline.keep_info(info)
            self.pipeline.convert(original, self.pipeline.target, None, info=info)
        times.log()

    def _info(self, original: Path) -> PhotoInfo | None:
        """The photo info of the ``original`` file itself (no photo of the index)."""
        config, full = self.pipeline.config, self.pipeline.full_info
        if not (full or info_stamp.is_on(config)):
            return None
        with PhotoIndex(config.get("photo_db_file")) as index:  # the place names
            return stamp_info(config, self.pipeline.magick, index, original, full=full)

    def _newest_original(self) -> Path:
        newest = self.originals.newest()
        if newest is None:
            pattern = self.originals.directory / f"{self.originals.name}.*"
            raise UpdateError(f"No file: {pattern}!")
        return newest

    def overlays(self) -> None:
        """Put the overlays on the clean converted photo again (the picture of a
        plugin changed): no new conversion."""
        clean = self.pipeline.clean
        if not clean.is_file():  # a calibration pattern, convert=0
            raise UpdateError(f"No converted photo to put the overlays on: {clean}!")
        self.pipeline.compose(
            clean, self.pipeline.target, None, self.pipeline.stored_info()
        )

    def temporary(self) -> None:
        """Make the picture of the temporary content (a message on the whole
        screen on the clean converted photo, a strip on the photo with its
        overlays, an image of a user converted like a photo with the overlays,
        a picture of a plugin converted for the whole display); the service
        shows it."""
        content = ContentFile(paths.TEMPORARY_FILE).read()
        if content is None:
            raise UpdateError("No temporary content to show!")
        target = picture_file(self.pipeline.target)
        if content.kind is Kind.IMAGE:
            self._image(existing(Path(content.image)), target, content.owner)
            return
        clean = self.pipeline.clean
        # the strip keeps the overlays: on the photo with them
        on_overlays = content.layout is Layout.STRIP or not clean.is_file()
        base = existing(self.pipeline.target) if on_overlays else clean
        message_picture(
            base, target, content.text, content.layout, self.pipeline.config
        )

    def _image(self, image: Path, target: Path, owner: str) -> None:
        """The image of the temporary content as ``target``: a plugin's picture
        fills the display, a user's image gets the tiles and the weather as a
        photo (its clean conversion isn't kept: the overlays wait meanwhile)."""
        if owner:
            self.pipeline.convert_plain(image, target)
            return
        self.pipeline.convert(image, target, None, thumbnails=False)
        clean_file(target).unlink(missing_ok=True)

    def test_display(self, file: Path | None = None) -> None:
        """Show ``file`` (default: the converted photo) on the display."""
        self.pipeline.show(existing(file or self.pipeline.target))

    def redisplay(self) -> None:
        """Convert and show the original photo again (e.g. a new one uploaded)."""
        self.test_convert()
        self.test_display()

    def calibrate(self) -> None:
        """Make the pattern of the display safe area the converted photo (and its
        thumbnail); the service shows it, the next photo change replaces it (no
        overlays are put on it)."""
        try:
            self._pattern(calibration_image)
        except ValueError as error:
            raise UpdateError(f"No calibration pattern: {error}") from error

    def test_pattern(self) -> None:
        """Make the test pattern of the display the converted photo, like
        :meth:`calibrate`."""
        self._pattern(partial(pattern_image, Pattern.from_config(self.pipeline.config)))

    def welcome(self) -> None:
        """Make the welcome screen (the address of the WebUI) the converted photo,
        like :meth:`calibrate`."""
        self._pattern(partial(welcome_image, Welcome.from_config(self.pipeline.config)))

    def _pattern(self, draw: DrawPattern) -> None:
        config = self.pipeline.config
        self.pipeline.clean.unlink(missing_ok=True)
        size = (config.getint("image_width"), config.getint("image_height"))
        image = draw(
            size, Orientation.from_config(config), SafeMargins.from_config(config)
        )
        save_calibration(
            image, self.pipeline.target, Path(Thumbnails.from_config(config).converted)
        )

    def convert(self, source: Path, destination: Path) -> Path:
        """Convert ``source`` to a BMP file ``destination`` (a folder: the file
        name of ``source``); return the converted file.

        ``source`` is left untouched (1.x auto-oriented it and let plugins edit it).
        """
        existing(source)
        try:
            self.pipeline.magick.image_format(str(source))
        except ImageMagickError as error:
            raise UpdateError(f"Unknown file {source} format! {error}") from error
        if destination.is_dir():
            destination /= source.name
        target = destination.with_suffix(CONVERTED_SUFFIX)
        with tempfile.TemporaryDirectory() as directory:
            copy = Path(directory, source.name)
            shutil.copyfile(source, copy)
            converted = Path(directory, target.name)  # its clean photo stays there
            self.pipeline.convert(copy, converted, None, thumbnails=False)
            shutil.move(converted, target)
        return target
