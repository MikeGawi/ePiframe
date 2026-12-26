"""The photo change's side of the prefetch queue (:mod:`epiframe.update.prefetch`).

The change shows the first entry of the queue that still fits: one of the usual
photos (its settings may have changed meanwhile, the hours of a cadence too), not
the photo on the frame, not one that can't be converted. A cached file is copied
to the original photo file (the WebUI and the bot offer it), an entry without a
file is fetched as before (a local photo; a pending entry whose file the
prefetch is still fetching). Shown, an entry with a file goes to the pool.

Without the internet and the queue empty, the pool is shown round (the oldest
first, never the photo on the frame); the random cycle and the order of the
photos are not touched by it.
"""

from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from epiframe.config.property import ValueSource
from epiframe.core.logs import get_logger
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.photos.queue import Entry, State
from epiframe.photos.selection import Selection
from epiframe.update.fetch import Fetched, Fetcher, Originals
from epiframe.update.prefetch import queue_length, remove_file, same

ATTEMPTS = 3  # entries whose file can't be got before the change picks one itself

log = get_logger("update")


@dataclass(frozen=True)
class Taken:
    """The photo to show and its file; ``entry``: from the queue or the pool."""

    photo: Photo
    fetched: Fetched
    entry: Entry | None = None
    pooled: bool = False  # shown again from the pool: not a new photo


class QueuedPhotos:
    def __init__(
        self, config: ValueSource, fetcher: Fetcher, originals: Originals
    ) -> None:
        self.config = config
        self.fetcher = fetcher
        self.originals = originals

    @property
    def on(self) -> bool:
        return queue_length(self.config) > 0

    def take(self, index: PhotoIndex, selection: Selection) -> Taken | None:
        """The first entry of the queue that can be shown (``None``: none)."""
        for _, entry in zip(
            range(ATTEMPTS), self._fitting(index, selection), strict=False
        ):
            taken = self._take(index, entry)
            if taken is not None:
                return taken
        return None

    def _fitting(self, index: PhotoIndex, selection: Selection) -> Iterator[Entry]:
        """The entries that can be shown now (read one by one: the others are
        dropped only up to the one taken)."""
        on_frame = index.on_frame() or index.last_shown()
        return (
            entry
            for entry in index.queued()
            if self._fits(index, entry, selection, on_frame)
        )

    def take_matching(
        self, index: PhotoIndex, selection: Selection, exclude: Photo
    ) -> Taken | None:
        """The first entry of ``selection`` (the second photo of a pair) that
        isn't ``exclude``; the others stay queued."""
        for entry in index.queued():
            if (
                not same(entry.photo, exclude)
                and index.selects(entry.photo, selection)
                and not index.is_broken(entry.photo)
            ):
                return self._take(index, entry)
        return None

    def _take(self, index: PhotoIndex, entry: Entry) -> Taken | None:
        try:
            fetched = self._file(entry)
        except Exception as error:
            log.error(f"Fail! The queued photo wasn't retrieved: {error}")
            self.forget(index, entry)
            return None
        index.set_shown(entry.entry)
        return Taken(entry.photo, fetched, entry)

    def _fits(
        self,
        index: PhotoIndex,
        entry: Entry,
        selection: Selection,
        on_frame: Photo | None,
    ) -> bool:
        """Whether ``entry`` can be shown now; the others are dropped."""
        if same(entry.photo, on_frame) or not index.selects(entry.photo, selection):
            self.forget(index, entry)
            return False
        if index.is_broken(entry.photo):
            log.info(f"Skipped, it couldn't be converted:\n{entry.photo}")
            index.mark_shown(entry.photo, selection)
            self.forget(index, entry)
            return False
        return True

    def _file(self, entry: Entry) -> Fetched:
        if entry.state is State.READY and entry.path is not None:
            log.info("The photo was fetched ahead")
            return Fetched(self.originals.copy(Path(entry.path)), entry.description)
        return self.fetcher.fetch(entry.photo)

    def from_pool(self, index: PhotoIndex) -> Taken | None:
        """A shown photo again, the oldest of the pool that isn't on the frame."""
        on_frame = index.on_frame()
        for entry in index.pooled():
            if same(entry.photo, on_frame) or entry.path is None:
                continue
            if not Path(entry.path).is_file():
                index.drop([entry.entry])
                continue
            fetched = Fetched(self.originals.copy(Path(entry.path)), entry.description)
            rotated = replace(entry, entry=index.rotate(entry.entry))
            log.info(f"No new photo can be got: one shown before again\n{entry.photo}")
            return Taken(entry.photo, fetched, rotated, pooled=True)
        return None

    def pooled_file(self, index: PhotoIndex, photo: Photo) -> Fetched | None:
        """The pooled file of ``photo`` (this version of it), if there is one;
        the pool keeps its order (going back to a photo shown before)."""
        for entry in index.pooled():
            if entry.photo == photo and entry.path and Path(entry.path).is_file():
                log.info("The photo is in the pool")
                return Fetched(self.originals.copy(Path(entry.path)), entry.description)
        return None

    @staticmethod
    def forget(index: PhotoIndex, entry: Entry) -> None:
        """Drop ``entry`` and its file (it can't be shown)."""
        remove_file(entry)
        index.drop([entry.entry])
