"""Commands working on single photo files: ``test-convert``, ``test-display``,
``redisplay``, ``convert``, ``prepare --calibrate`` and ``prepare --overlays``."""

import shutil
import tempfile
from pathlib import Path

from epiframe.display.calibration import calibration_image, save_calibration
from epiframe.processing.imagemagick import ImageMagickError, Thumbnails
from epiframe.processing.orientation import Orientation, SafeMargins
from epiframe.update import UpdateError
from epiframe.update.fetch import Originals
from epiframe.update.pipeline import Pipeline
from epiframe.update.times import Step, StepTimes

CONVERTED_SUFFIX = ".bmp"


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
            self.pipeline.convert(original, self.pipeline.target, None)
        times.log()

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
        self.pipeline.compose(clean, self.pipeline.target, None)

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
        config = self.pipeline.config
        self.pipeline.clean.unlink(missing_ok=True)
        size = (config.getint("image_width"), config.getint("image_height"))
        try:
            image = calibration_image(
                size, Orientation.from_config(config), SafeMargins.from_config(config)
            )
        except ValueError as error:
            raise UpdateError(f"No calibration pattern: {error}") from error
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
