"""The photo update: sync the sources, pick, fetch, convert and show a photo."""

import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from enum import Enum

from epiframe.config.property import ValueSource
from epiframe.core.files import try_lock
from epiframe.core.interval import IntervalMultiplier
from epiframe.core.logs import get_logger
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.photos.selection import Selection
from epiframe.plugins.manager import PluginManager
from epiframe.processing.imagemagick import ImageMagick, ImageMagickError
from epiframe.sources.drive import DriveSource
from epiframe.update import UpdateError
from epiframe.update.cadence import Turn, plan_turn, turn_shown
from epiframe.update.fetch import Fetched, Fetcher, Originals
from epiframe.update.info import stamp_info
from epiframe.update.pipeline import Pipeline
from epiframe.update.sources import Sources, drive_source, index_lock_file
from epiframe.update.times import Step, StepTimes

ATTEMPTS = 3  # photos tried when a file can't be retrieved or converted
SKIPS = 20  # photos known as broken that are skipped in one update
# an empty index while the background indexing runs (e.g. the first start):
# the photo change waits for its first photos, checking every INDEX_POLL seconds
INDEX_WAIT = 90
INDEX_POLL = 5

log = get_logger("update")


class Mode(Enum):
    """What the update does with the photo."""

    SHOW = "show"  # mark it shown, show it
    PREPARE = "prepare"  # mark it shown, don't show it (test; the service shows it)
    NO_SKIP = "no-skip"  # leave the index and the display time alone, don't show it


class PhotoUpdate:
    """One update of the configuration ``config``."""

    def __init__(
        self,
        config: ValueSource,
        plugins: PluginManager,
        pipeline: Pipeline,
        mode: Mode = Mode.SHOW,
        *,
        defer_full_scans: bool = False,
    ) -> None:
        self.config = config
        self.mode = mode
        self.defer_full_scans = defer_full_scans  # the service's photo change
        self.sleep: Callable[[float], None] = time.sleep
        self.pipeline = pipeline
        self._drive: DriveSource | None = None
        self.sources = Sources(config, plugins, self.drive)
        self.originals = Originals(config, pipeline.magick)
        self.fetcher = Fetcher(self.originals, plugins, self.drive)

    @property
    def magick(self) -> ImageMagick:
        return self.pipeline.magick

    def drive(self) -> DriveSource:
        """The Google Drive source (created on first use)."""
        if self._drive is None:
            self._drive = drive_source(self.config)
        return self._drive

    def run(self) -> None:
        """Do the update; raise ``UpdateError`` when it stops."""
        times = StepTimes()
        with PhotoIndex(self.config.get("photo_db_file")) as index:
            selection = self._sync(index)
            self._prepare(index, self._turn(index, selection), times)
        times.log()
        if self.mode is Mode.SHOW:
            self.pipeline.show(self.pipeline.target)

    def _sync(self, index: PhotoIndex) -> Selection:
        """Bring the index up to date; return which photos may be shown."""
        log.info("Checking sources...")
        self.sources.check()
        log.info("OK!")
        with self._full_scans() as full_scans:
            self.sources.sync(index, full_scans=full_scans)
            return self._selection(index)

    def _prepare(self, index: PhotoIndex, turn: Turn, times: StepTimes) -> None:
        """Get and convert the next photo; after one that can't be converted the
        next one is tried."""
        failed: list[Photo] = []
        while True:
            with times.measure(Step.GETTING):
                last = failed[-1] if failed else None
                photo, fetched = self._get(index, turn, last)
                info = stamp_info(
                    self.config,
                    self.magick,
                    index,
                    fetched.path,
                    photo=photo,
                    description=fetched.description,
                )
            try:
                with times.measure(Step.CONVERSION):
                    self.pipeline.prepare(fetched.path, photo, info)
                break
            except UpdateError as error:
                failed.append(photo)
                if len(failed) >= min(ATTEMPTS, index.count(turn.selection)):
                    raise
                log.error(str(error))
        # the photos are broken, not the settings: this one was converted
        index.converted(photo, {*failed} - {photo})
        self._turn_shown(index, turn)

    def _get(
        self, index: PhotoIndex, turn: Turn, failed: Photo | None
    ) -> tuple[Photo, Fetched]:
        """Pick the next photo (after the ``failed`` one) and get its file."""
        photo, fetched = self._fetch(index, turn, failed)
        self._multiplier(fetched)
        self._mark_shown(index, turn, photo)  # the next update goes on from it
        return photo, fetched

    def _mark_shown(self, index: PhotoIndex, turn: Turn, photo: Photo) -> None:
        if self.mode is not Mode.NO_SKIP:
            index.mark_shown(photo, turn.selection, remember=turn.usual)

    def _turn_shown(self, index: PhotoIndex, turn: Turn) -> None:
        if self.mode is not Mode.NO_SKIP:
            turn_shown(index, turn)

    def _full_scans(self) -> AbstractContextManager[bool]:
        """Whether this update does due full scans: not the service's (its
        background indexing does them), not while the indexing runs."""
        if self.defer_full_scans:
            return nullcontext(False)
        return try_lock(index_lock_file(self.config))

    def _turn(self, index: PhotoIndex, selection: Selection) -> Turn:
        """What this photo change picks from (the cadence of the plugin sources)."""
        turn = plan_turn(self.config, self.sources.plugins.sources(), index, selection)
        if not turn.usual:
            names = ", ".join(sorted(turn.selection.sources or ()))
            log.info(f"The turn of the plugin source: {names}")
        return turn

    def _selection(self, index: PhotoIndex) -> Selection:
        total = self._wait_for_photos(index) if self.sources.deferred else index.count()
        log.info(f"Found {total} photos")
        if not total:
            raise UpdateError("No photos in sources!")
        log.info("Filtering photos...")
        try:
            selection = Selection.from_config(
                self.config.get("photos_from"),
                self.config.get("photos_to"),
                self.config.get("no_photos"),
                self.config.get("sorting"),
            )
        except ValueError as error:
            raise UpdateError(f"Error parsing configured filtering: {error}") from error
        filtered = index.count(selection)
        log.info(f"Filtered {filtered} photos")
        if not filtered:
            raise UpdateError("No photos after filtering!")
        return selection

    def _wait_for_photos(self, index: PhotoIndex) -> int:
        """The number of photos; an empty index is checked again for
        ``INDEX_WAIT`` seconds (the background indexing writes them in batches)."""
        total = index.count()
        for _ in range(INDEX_WAIT // INDEX_POLL):
            if total:
                break
            log.info("Waiting for the first photos of the background indexing...")
            self.sleep(INDEX_POLL)
            total = index.count()
        return total

    def _pick(self, index: PhotoIndex, turn: Turn, failed: Photo | None) -> Photo:
        """The next photo, without the ones that could never be converted."""
        photo = self._next(index, turn, failed)
        for _ in range(SKIPS):
            if not index.is_broken(photo):
                break
            log.info(f"Skipped, it couldn't be converted:\n{photo}")
            self._mark_shown(index, turn, photo)
            photo = self._next(index, turn, photo)
        return photo  # only broken ones: try it, the cause may be gone

    def _next(self, index: PhotoIndex, turn: Turn, failed: Photo | None) -> Photo:
        # after a failed photo the next one is picked as if it was shown
        if bool(self.config.getint("randomize")) or not turn.usual:
            photo = index.random_photo(turn.selection, exclude=failed)
        else:
            photo = index.next_photo(turn.selection, after=failed)
        if photo is None:  # the photos were counted before; removed meanwhile?
            raise UpdateError("No photos after filtering!")
        return photo

    def _fetch(
        self, index: PhotoIndex, turn: Turn, failed: Photo | None
    ) -> tuple[Photo, Fetched]:
        photo = failed
        for _ in range(ATTEMPTS):
            if photo is not None:
                log.info("Retrying with the new photo...")
            photo = self._pick(index, turn, photo)
            log.info(f"Photo to show:\n{photo}")
            self.originals.remove()
            log.info("Getting next photo...")
            try:
                fetched = self.fetcher.fetch(photo)
            except Exception as error:
                log.error(f"Fail! File was not retrieved! Error: {error}")
                continue
            log.info("Success!")
            return photo, fetched
        raise UpdateError(f"No photo retrieved in {ATTEMPTS} attempts!")

    def _multiplier(self, fetched: Fetched) -> None:
        """Store the display time multiplier from the photo's hot word."""
        if not bool(self.config.getint("interval_mult")) or self.mode is Mode.NO_SKIP:
            return
        multiplier = IntervalMultiplier(self.config.get("interval_mult_file"))
        multiplier.remove()
        multiplier.save_from_description(
            fetched.description or self._comment(fetched),
            self.config.get("interval_mult_hotword"),
            self.config.getint("interval_max_mult"),
        )

    def _comment(self, fetched: Fetched) -> str:
        try:
            return self.magick.comment(str(fetched.path))
        except ImageMagickError:
            return ""
