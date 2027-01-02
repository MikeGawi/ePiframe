"""The background prefetch (``epiframe prefetch``): the next photos are picked
and their files fetched ahead (:mod:`epiframe.photos.queue`), so the photo
changes go on without the internet.

The service runs it after every photo change, when the internet is back and
every :data:`~epiframe.service.daemon.PREFETCH_CHECK` seconds while the queue
isn't full (``prefetch_photos`` entries). One runs at a time (a lock file in
``cache_path``).

The picks follow the order of the settings (``randomize``, ``sorting``, the
filters) from the last queued photo: never one already queued, never the one
before it (no photo twice in a row). The random cycle is counted when a photo is
shown, not when it is queued. Not picked: the pictures of the plugin sources that
aren't ``with`` (their cadence picks them at the change). Only the files of
Google Drive and of the plugins with ``fetch_photo`` are fetched (into
``cache_path``); a local photo is queued without a file.

The cache holds at most :data:`CACHE_BYTES` (the queue first), the pool the last
:data:`POOL_PHOTOS` shown files. A pick whose file can't be fetched (no
internet) ends the run: the next one tries again.
"""

from collections.abc import Callable
from dataclasses import replace
from functools import cache
from pathlib import Path

from epiframe.config.property import ValueSource
from epiframe.core.files import try_lock
from epiframe.core.logs import get_logger
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.photos.queue import Entry, State
from epiframe.photos.selection import Selection
from epiframe.plugins.manager import PluginManager
from epiframe.processing.imagemagick import ImageMagick
from epiframe.sources.drive import DriveSource
from epiframe.update import order
from epiframe.update.cadence import Turn, not_usual
from epiframe.update.fetch import Fetcher, Originals
from epiframe.update.sources import drive_source

POOL_PHOTOS = 10  # shown files kept for the offline pool
CACHE_BYTES = 300 * 1024 * 1024  # all files of the queue and the pool
LOCK_FILE = "prefetch.lock"
FILE_PREFIX = "photo_"  # cached files: photo_<entry>.<extension>

log = get_logger("update")


def cache_folder(config: ValueSource) -> Path:
    return Path(config.get("cache_path"))


def queue_length(config: ValueSource) -> int:
    return config.getint("prefetch_photos")


def queue_selection(config: ValueSource, plugins: PluginManager) -> Selection:
    """The photos the queue picks from (``ValueError``: wrong filter settings)."""
    selection = Selection.from_config(
        config.get("photos_from"),
        config.get("photos_to"),
        config.get("no_photos"),
        config.get("sorting"),
    )
    return replace(selection, excluded=not_usual(plugins.sources()))


def remove_file(entry: Entry) -> None:
    if entry.path is not None:
        Path(entry.path).unlink(missing_ok=True)


def same(first: Photo | None, second: Photo | None) -> bool:
    return (
        first is not None
        and second is not None
        and (first.source, first.id) == (second.source, second.id)
    )


def _valid(index: PhotoIndex, entry: Entry, selection: Selection) -> bool:
    """Whether ``entry`` stays: not left pending, its file there, still selected."""
    if entry.state is State.PENDING:
        return False
    if entry.path is not None and not Path(entry.path).is_file():
        return False
    return index.selects(entry.photo, selection)


def _last(config: ValueSource, index: PhotoIndex) -> tuple[Photo | None, Photo | None]:
    """The photo the order goes on from (the last queued or the last usual one;
    a new photo queued first is out of the order) and the one the pick must
    differ from (the last queued, or on the frame: e.g. a picture of a cadence
    source)."""
    queued = [entry.photo for entry in index.queued()]
    last = _last_in_order(config, index, queued) or index.last_shown()
    return last, queued[-1] if queued else index.on_frame() or last


def _last_in_order(
    config: ValueSource, index: PhotoIndex, queued: list[Photo]
) -> Photo | None:
    """The last of the ``queued`` photos that isn't a new one (shown first)."""
    in_order = [photo for photo in queued if not order.is_new(config, index, photo)]
    return in_order[-1] if in_order else None


class Prefetch:
    """One run of the background prefetch."""

    def __init__(
        self,
        config: ValueSource,
        plugins: PluginManager,
        originals: Originals,
        drive: Callable[[], DriveSource] | None = None,
    ) -> None:
        self.config = config
        self.plugins = plugins
        self.fetcher = Fetcher(
            originals, plugins, drive or cache(lambda: drive_source(config))
        )
        self.folder = cache_folder(config)

    def run(self) -> int:
        """Fill the queue; return the number of photos added."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with try_lock(self.folder / LOCK_FILE) as locked:
            if not locked:
                log.info("The prefetch runs already")
                return 0
            with PhotoIndex(self.config.get("photo_db_file")) as index:
                return self._run(index)

    def _run(self, index: PhotoIndex) -> int:
        length = queue_length(self.config)
        selection = queue_selection(self.config, self.plugins)
        self._clean(index, selection, keep=length > 0)
        added = self._fill(index, length, replace(selection, unqueued=True))
        self._evict(index)
        if added:
            log.info(f"Prefetched {added} photos ({len(index.queued())} queued)")
        return added

    def _fill(self, index: PhotoIndex, length: int, selection: Selection) -> int:
        added = 0
        # at most length tries: an entry may be shown meanwhile
        while added < length and self._room(index, length):
            photo = self._pick(index, selection)
            if photo is None or not self._add(index, photo):
                break
            added += 1
        return added

    def _clean(self, index: PhotoIndex, selection: Selection, *, keep: bool) -> None:
        """Drop what a stopped run left (pending entries, files without an entry),
        the entries that the settings don't select anymore and pooled entries
        without their files; everything with ``keep=False`` (the prefetch off)."""
        for entry in index.queued() + index.pooled():
            if not (keep and _valid(index, entry, selection)):
                remove_file(entry)
                index.drop([entry.entry])
        self._remove_unknown(index.cached_paths())

    def _remove_unknown(self, known: set[str]) -> None:
        """The cached files without an entry (a run stopped while fetching)."""
        for file in self.folder.glob(f"{FILE_PREFIX}*"):
            if str(file) not in known:
                file.unlink(missing_ok=True)

    @staticmethod
    def _room(index: PhotoIndex, length: int) -> bool:
        """Whether the queue and the cache have room for another photo."""
        if len(index.queued()) >= length:
            return False
        if index.cached_size() < CACHE_BYTES:
            return True
        log.info("The photo cache is full")
        return False

    def _pick(self, index: PhotoIndex, selection: Selection) -> Photo | None:
        """The photo after the last queued one (or the one on the frame);
        ``None``: no other photo can follow it."""
        last, before = _last(self.config, index)
        photo = order.pick(
            self.config, index, Turn(selection), after=last, exclude=before
        )
        return None if photo is None or same(photo, before) else photo

    def _add(self, index: PhotoIndex, photo: Photo) -> bool:
        """Queue ``photo`` (its file fetched first); ``False``: it can't be."""
        if not self.fetcher.cached(photo):
            index.enqueue(photo, State.READY)
            return True
        entry = index.enqueue(photo, State.PENDING)
        try:
            fetched = self.fetcher.fetch_into(
                photo, self.folder, f"{FILE_PREFIX}{entry}"
            )
        except Exception as error:
            log.error(f"The photo wasn't prefetched: {error}\n{photo}")
            index.drop([entry])
            return False
        path = fetched.path
        if not index.set_ready(
            entry, str(path), fetched.description, path.stat().st_size
        ):
            path.unlink(missing_ok=True)  # shown meanwhile, fetched at its change
        return True

    @staticmethod
    def _evict(index: PhotoIndex) -> None:
        """Drop the oldest pooled files beyond the limits."""
        pooled = index.pooled()
        size = index.cached_size()
        for number, entry in enumerate(pooled):
            if len(pooled) - number <= POOL_PHOTOS and size <= CACHE_BYTES:
                break
            remove_file(entry)
            index.drop([entry.entry])
            size -= entry.size


def run_prefetch(config: ValueSource, plugins: PluginManager) -> None:
    """``epiframe prefetch``: fill the queue (the service runs it)."""
    magick = ImageMagick(config.get("convert_bin_path"))
    Prefetch(config, plugins, Originals(config, magick)).run()
