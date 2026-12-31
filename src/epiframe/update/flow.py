"""The photo update: sync the sources, pick, fetch, convert and show a photo.

With the prefetch queue (``prefetch_photos``) the usual photo is its first entry
(:mod:`epiframe.update.queued`); without one it is picked and fetched here.
When nothing can be fetched (no internet) a photo of the offline pool is shown
again, else a local photo (the local folder, plugins without ``fetch_photo``).
"""

import os
import shutil
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from datetime import datetime
from enum import Enum

from epiframe.config import paths
from epiframe.config.property import ValueSource
from epiframe.core.files import try_lock
from epiframe.core.interval import NO_MULTIPLIER, IntervalMultiplier, multiplier_of
from epiframe.core.logs import get_logger
from epiframe.photos.index import PhotoIndex
from epiframe.photos.info import PhotoInfo
from epiframe.photos.model import Photo
from epiframe.photos.selection import Selection
from epiframe.plugins.manager import PluginManager
from epiframe.processing.imagemagick import ImageMagick, ImageMagickError
from epiframe.sources.drive import DRIVE_SOURCE, DriveSource
from epiframe.sources.local import LOCAL_SOURCE
from epiframe.update import UpdateError, order
from epiframe.update.cadence import Turn, plan_turn, turn_shown
from epiframe.update.fetch import Fetched, Fetcher, Originals
from epiframe.update.info import stamp_info
from epiframe.update.pairs import Pairs
from epiframe.update.pipeline import Pipeline
from epiframe.update.queued import QueuedPhotos, Taken
from epiframe.update.sources import Sources, drive_source, index_lock_file
from epiframe.update.times import Step, StepTimes
from epiframe.uploads.queue import KEPT_FOLDER, Upload, UploadQueue

ATTEMPTS = 3  # photos tried when a file can't be retrieved or converted
SKIPS = 20  # photos known as broken that are skipped in one update
# an empty index while the background indexing runs (e.g. the first start):
# the photo change waits for its first photos, checking every INDEX_POLL seconds
INDEX_WAIT = 90
INDEX_POLL = 5
NO_PREVIOUS = "No photo shown before to go back to"
# the source of the photos for the captions of the bot (plugins: their names)
SOURCE_NAMES = {LOCAL_SOURCE: "Local folder", DRIVE_SOURCE: "Google Drive"}
UPLOADED = "Uploaded"
UPLOADED_BY = "Uploaded by {}"

log = get_logger("update")


def _with_second(info: PhotoInfo | None, second: PhotoInfo | None) -> PhotoInfo:
    """The photo info of a pair (empty for a photo that has none: it is still a
    pair)."""
    return replace(info or PhotoInfo(), second=second or PhotoInfo())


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
        self.queue = QueuedPhotos(config, self.fetcher, self.originals)
        self.pairs = Pairs(config, pipeline, self.fetcher, self.queue, self.originals)
        self.uploads = UploadQueue(paths.UPLOAD_DIR)
        self.now: Callable[[], datetime] = lambda: datetime.now().astimezone()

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
            if not self._uploaded(index, times):
                selection = self._sync(index)
                self._prepare(index, self._turn(index, selection), times)
                self._library_shown()
        times.log()
        if self.mode is Mode.SHOW:
            self.pipeline.show(self.pipeline.target)

    def previous(self) -> None:
        """Show the photo shown before the one on the frame (each time one
        further back); the cycle and the order of the photos don't change."""
        times = StepTimes()
        with PhotoIndex(self.config.get("photo_db_file")) as index:
            found = index.previous(index.on_frame())
            if found is None:
                raise UpdateError(NO_PREVIOUS)
            number, photo = found
            with times.measure(Step.GETTING):
                fetched = self._previous_file(index, photo)
                self._multiplier(fetched)
                info = stamp_info(
                    self.config,
                    self.magick,
                    index,
                    fetched.path,
                    photo=photo,
                    description=fetched.description,
                    source=self._source_name(photo),
                    full=self.pipeline.full_info,
                )
            with times.measure(Step.CONVERSION):
                self.pipeline.prepare(fetched.path, photo, info)
            index.set_on_frame(photo)
            index.went_back(number)
            self._library_shown()
        times.log()
        if self.mode is Mode.SHOW:
            self.pipeline.show(self.pipeline.target)

    # ---------------------------------------------------------------- uploads

    def _uploaded(self, index: PhotoIndex, times: StepTimes) -> bool:
        """Show the next uploaded photo, if one waits; return whether it is
        shown (one that can't be shown is dropped: a photo of the library then)."""
        if self.mode is Mode.NO_SKIP:
            return False
        upload = self.uploads.take(self.now())
        if upload is None:
            return False
        try:
            self._show_upload(index, upload, times)
        except UpdateError as error:
            log.error(f"The uploaded photo can't be shown: {error}")
            self.uploads.done()
            return False
        return True

    def _show_upload(self, index: PhotoIndex, upload: Upload, times: StepTimes) -> None:
        log.info(f"The uploaded photo: {upload.file}")
        caption = upload.options.caption
        with times.measure(Step.GETTING):
            self.originals.remove()
            try:
                original = self.originals.copy(self.uploads.path(upload))
            except OSError as error:
                raise UpdateError(f"No file of the upload: {error}") from error
            kept = self._keep(index, upload)
            self._multiplier(Fetched(original, caption))
            source = UPLOADED_BY.format(upload.sender) if upload.sender else UPLOADED
            info = stamp_info(
                self.config,
                self.magick,
                index,
                original,
                photo=kept,
                description=caption,
                source=source,
                full=self.pipeline.full_info,
            )
        with times.measure(Step.CONVERSION):
            self.pipeline.prepare(original, kept, info)

    def _keep(self, index: PhotoIndex, upload: Upload) -> Photo | None:
        """With ``keep``: a copy of ``upload`` in the local folder, a photo of the
        library now, shown (``None``: not kept, logged)."""
        if not upload.options.keep:
            return None
        if not self.sources.use_local:
            log.warning("The uploaded photo isn't kept: the local source is off")
            return None
        folder = self.config.get("local_path")
        if bool(self.config.getint("local_subfolders")):
            folder = os.path.join(folder, KEPT_FOLDER)
        target = os.path.join(folder, self.uploads.kept_name(upload, self.now()))
        try:
            os.makedirs(folder, exist_ok=True)
            shutil.copyfile(self.uploads.path(upload), target)
        except OSError as error:
            log.warning(f"The uploaded photo isn't kept in the local folder: {error}")
            return None
        log.info(f"The uploaded photo is kept in the local folder: {target}")
        return self._shown_kept(index, Photo(target, LOCAL_SOURCE, self.now()))

    def _shown_kept(self, index: PhotoIndex, photo: Photo) -> Photo:
        """The kept ``photo`` in the index, as shown (not again as a new photo)."""
        try:
            with self._full_scans() as full_scans:
                self.sources.sync(index, full_scans=full_scans)
        except Exception as error:  # the upload is shown anyway
            log.warning(f"The sources couldn't be checked: {error}")
            return photo
        index.mark_shown(photo, Selection(), remember=False)
        index.set_on_frame(photo)
        return photo

    def _library_shown(self) -> None:
        """A photo of the library is on the frame: not the upload any more."""
        if self.mode is not Mode.NO_SKIP:
            self.uploads.done()

    def _source_name(self, photo: Photo) -> str:
        """The name of the source of ``photo`` for the captions of the bot."""
        plugins = {
            plugin.source: plugin.name for plugin in self.sources.plugins.sources()
        }
        return (SOURCE_NAMES | plugins).get(photo.source, photo.source)

    # ---------------------------------------------------------------- library

    def _previous_file(self, index: PhotoIndex, photo: Photo) -> Fetched:
        log.info(f"The photo shown before:\n{photo}")
        self.originals.remove()
        fetched = self.queue.pooled_file(index, photo)
        if fetched is not None:
            return fetched
        try:
            return self.fetcher.fetch(photo)
        except Exception as error:
            raise UpdateError(
                f"The photo shown before wasn't retrieved: {error}"
            ) from error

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
                taken, info = self._paired(index, turn, self._get(index, turn, last))
                photo, fetched = taken.photo, taken.fetched
            try:
                with times.measure(Step.CONVERSION):
                    self.pipeline.prepare(fetched.path, photo, info)
                break
            except UpdateError as error:
                failed.append(photo)
                self._not_converted(index, taken)
                if len(failed) >= min(ATTEMPTS, index.count(turn.selection)):
                    raise
                log.error(str(error))
        # the photos are broken, not the settings: this one was converted
        index.converted(photo, {*failed} - {photo})
        self._shown(index, turn, taken)

    def _paired(
        self, index: PhotoIndex, turn: Turn, taken: Taken
    ) -> tuple[Taken, PhotoInfo | None]:
        """``taken`` with its second photo joined to it (``photo_pairs``) and the
        photo info of both."""
        pair = self.pairs.second(index, turn, taken, mark=self.mode is not Mode.NO_SKIP)
        if pair is None:
            return taken, self._info(index, taken)
        info, second = self._info(index, pair.first), self._info(index, pair.second)
        multiplier = self._multiplier_of(pair.second.fetched)
        joined = self.pairs.join(pair)
        if joined is None:
            return taken, info
        self._longer(multiplier)
        self._mark_second(index, turn, pair.second.photo)
        return joined, _with_second(info, second)

    def _mark_second(self, index: PhotoIndex, turn: Turn, photo: Photo) -> None:
        """The second photo of a pair counts as shown; the order goes on after
        the first one."""
        if self.mode is not Mode.NO_SKIP:
            index.mark_shown(photo, turn.selection, remember=False)

    def _info(self, index: PhotoIndex, taken: Taken) -> PhotoInfo | None:
        return stamp_info(
            self.config,
            self.magick,
            index,
            taken.fetched.path,
            photo=taken.photo,
            description=taken.fetched.description,
            source=self._source_name(taken.photo),
            full=self.pipeline.full_info,
        )

    def _not_converted(self, index: PhotoIndex, taken: Taken) -> None:
        """Its cached file (of the queue or the pool) isn't kept."""
        if taken.entry is not None:
            self.queue.forget(index, taken.entry)

    def _shown(self, index: PhotoIndex, turn: Turn, taken: Taken) -> None:
        if self.mode is Mode.NO_SKIP:
            return
        index.set_on_frame(taken.photo)
        index.add_history(taken.photo)
        if not taken.pooled:
            turn_shown(index, turn)

    def _get(self, index: PhotoIndex, turn: Turn, failed: Photo | None) -> Taken:
        """Pick the next photo (after the ``failed`` one) and get its file."""
        self.originals.remove()
        taken = self._from_queue(index, turn) or self._fetch(index, turn, failed)
        self._multiplier(taken.fetched)
        if not taken.pooled:  # the next update goes on from it
            self._mark_shown(index, turn, taken.photo)
        return taken

    def _from_queue(self, index: PhotoIndex, turn: Turn) -> Taken | None:
        if not (turn.usual and self.queue.on):
            return None
        taken = self.queue.take(index, turn.selection)
        if taken is not None:
            log.info(f"Photo to show:\n{taken.photo}")
        return taken

    def _mark_shown(self, index: PhotoIndex, turn: Turn, photo: Photo) -> None:
        if self.mode is not Mode.NO_SKIP:
            # a new photo shown first doesn't move the order of the others
            remember = turn.usual and not order.is_new(self.config, index, photo)
            index.mark_shown(photo, turn.selection, remember=remember)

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
        photo = order.pick(self.config, index, turn, after=failed, exclude=failed)
        if photo is None:  # the photos were counted before; removed meanwhile?
            raise UpdateError("No photos after filtering!")
        return photo

    def _fetch(self, index: PhotoIndex, turn: Turn, failed: Photo | None) -> Taken:
        photo = failed
        for _ in range(ATTEMPTS):
            if photo is not None:
                log.info("Retrying with the new photo...")
            photo = self._pick(index, turn, photo)
            taken = self._fetch_one(photo)
            if taken is not None:
                return taken
        taken = self._offline(index, turn)
        if taken is None:
            raise UpdateError(f"No photo retrieved in {ATTEMPTS} attempts!")
        return taken

    def _fetch_one(self, photo: Photo) -> Taken | None:
        log.info(f"Photo to show:\n{photo}")
        self.originals.remove()
        log.info("Getting next photo...")
        try:
            fetched = self.fetcher.fetch(photo)
        except Exception as error:
            log.error(f"Fail! File was not retrieved! Error: {error}")
            return None
        log.info("Success!")
        return Taken(photo, fetched)

    def _offline(self, index: PhotoIndex, turn: Turn) -> Taken | None:
        """Nothing could be fetched: a photo of the pool again, else a local one."""
        taken = self.queue.from_pool(index) if self.queue.on else None
        if taken is not None:
            return taken
        local = self._local_sources()
        if not local:
            return None
        log.info("Trying a local photo...")
        selection = replace(turn.selection, sources=local, excluded=frozenset())
        try:
            photo = self._pick(index, Turn(selection), None)
        except UpdateError:  # no local photo
            return None
        return self._fetch_one(photo)

    def _local_sources(self) -> frozenset[str]:
        """The sources whose files are on the frame (none without a source that
        fetches its files: the photos tried were local)."""
        plugins = self.sources.plugins.sources()
        on_frame = {p.source for p in plugins if not p.implements("fetch_photo")}
        if not (self.sources.use_drive or len(on_frame) < len(plugins)):
            return frozenset()
        return frozenset(on_frame | self._local_folder())

    def _local_folder(self) -> set[str]:
        return {LOCAL_SOURCE} if self.sources.use_local else set()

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

    def _multiplier_of(self, fetched: Fetched) -> int:
        """The display time multiplier of the hot word of ``fetched``."""
        if not bool(self.config.getint("interval_mult")) or self.mode is Mode.NO_SKIP:
            return NO_MULTIPLIER
        text = fetched.description or self._comment(fetched)
        return multiplier_of(text, self.config.get("interval_mult_hotword"))

    def _longer(self, multiplier: int) -> None:
        """The longer of the stored multiplier and ``multiplier`` (a pair)."""
        stored = IntervalMultiplier(self.config.get("interval_mult_file"))
        if multiplier > stored.read():
            stored.save(min(multiplier, self.config.getint("interval_max_mult")))

    def _comment(self, fetched: Fetched) -> str:
        try:
            return self.magick.comment(str(fetched.path))
        except ImageMagickError:
            return ""
