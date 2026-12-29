"""Two photos side by side (``photo_pairs``): one picture of two photos.

On a frame wider than high two portrait photos are put side by side, on a
higher one two landscape photos one above the other. The first photo is the
one of the photo change; the second one is of the same shape (its size in the
index), the first fitting one of the prefetch queue, else the next one of the
order (random order: a random one not shown in this cycle), fetched at the
change. Without one,
or when they can't be joined, the first photo is shown alone.

The two files are joined into the original photo file (a JPEG of the visible
area of the display), so the WebUI, the bot and the plugins get one picture as
for one photo; each photo fills its half as a whole photo fills the display
(``background_color``). The plugin hooks get the first photo.
"""

from dataclasses import dataclass, replace
from pathlib import Path

from epiframe.config.property import ValueSource
from epiframe.core.logs import get_logger
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.photos.selection import Selection
from epiframe.processing.imagemagick import ImageMagickError
from epiframe.update.cadence import Turn
from epiframe.update.fetch import Fetched, Fetcher, Originals
from epiframe.update.pair_layout import Shape, pair_shape
from epiframe.update.pipeline import Pipeline
from epiframe.update.prefetch import same
from epiframe.update.queued import QueuedPhotos, Taken

PAIR_PREFIX = "pair_"  # the files of the two photos while they are joined
JOINED = "jpg"  # the extension of the joined original

log = get_logger("update")


@dataclass(frozen=True)
class Pair:
    """The two photos with their files aside (``original``: where the first
    one's file goes back when they aren't joined)."""

    first: Taken
    second: Taken
    original: Path
    shape: Shape


def _aside(taken: Taken, number: int) -> Taken:
    """``taken`` with its file renamed (the original photo file is free)."""
    path = taken.fetched.path
    work = path.with_name(f"{PAIR_PREFIX}{number}_{path.name}")
    path.replace(work)
    return replace(taken, fetched=replace(taken.fetched, path=work))


class Pairs:
    def __init__(
        self,
        config: ValueSource,
        pipeline: Pipeline,
        fetcher: Fetcher,
        queue: QueuedPhotos,
        originals: Originals,
    ) -> None:
        self.config = config
        self.pipeline = pipeline
        self.fetcher = fetcher
        self.queue = queue
        self.originals = originals

    @property
    def on(self) -> bool:
        return bool(self.config.getint("photo_pairs"))

    def second(
        self, index: PhotoIndex, turn: Turn, taken: Taken, *, mark: bool
    ) -> Pair | None:
        """The second photo for ``taken`` with both files aside (``None``: it is
        shown alone); ``mark``: the photo change counts it (the queue is used)."""
        shape = self._shape(index, turn, taken)
        if shape is None:
            return None
        original = taken.fetched.path
        first = _aside(taken, 1)
        selection = replace(turn.selection, portrait=shape.portrait)
        partner = self._partner(index, selection, taken.photo, mark)
        if partner is None:
            first.fetched.path.replace(original)
            return None
        log.info(f"The second photo of the pair:\n{partner.photo}")
        return Pair(first, _aside(partner, 2), original, shape)

    def _shape(self, index: PhotoIndex, turn: Turn, taken: Taken) -> Shape | None:
        """The shape of the pair of ``taken`` (``None``: it isn't paired)."""
        if not self._pairable(turn, taken):
            return None
        details = index.details(taken.photo)
        shape = pair_shape(self.pipeline.convert_settings())
        if details is None or details.portrait is not shape.portrait:
            return None
        return shape

    def _pairable(self, turn: Turn, taken: Taken) -> bool:
        """A usual photo of the change, not one shown again from the pool."""
        return self.on and turn.usual and not taken.pooled

    def _partner(
        self, index: PhotoIndex, selection: Selection, first: Photo, mark: bool
    ) -> Taken | None:
        queued = (
            self.queue.take_matching(index, selection, first)
            if mark and self.queue.on
            else None
        )
        return queued or self._fetched(index, selection, first)

    def _fetched(
        self, index: PhotoIndex, selection: Selection, first: Photo
    ) -> Taken | None:
        """The next photo of ``selection`` picked and fetched now."""
        photo = self._pick(index, replace(selection, unqueued=True), first)
        if photo is None or index.is_broken(photo):
            return None
        self.originals.remove()
        try:
            return Taken(photo, self.fetcher.fetch(photo))
        except Exception as error:
            log.error(f"The second photo wasn't retrieved: {error}")
            return None

    def _pick(
        self, index: PhotoIndex, selection: Selection, first: Photo
    ) -> Photo | None:
        if bool(self.config.getint("randomize")):
            photo = self._random(index, selection, first)
        else:
            photo = index.next_photo(selection, after=first)
        return None if photo is None or same(photo, first) else photo

    @staticmethod
    def _random(index: PhotoIndex, selection: Selection, first: Photo) -> Photo | None:
        photo = index.random_photo(selection, exclude=first)
        # a shown one only when none is left: it would start a new cycle
        return None if photo is None or index.is_shown(photo) else photo

    def join(self, pair: Pair) -> Taken | None:
        """The pair joined into the original photo file (``None``: they can't be,
        the first photo's file is back)."""
        target = self.originals.directory / f"{self.originals.name}.{JOINED}"
        first, second = pair.first.fetched.path, pair.second.fetched.path
        log.info("Joining the photos...")
        try:
            self.pipeline.magick.pair(
                (str(first), str(second)),
                str(target),
                pair.shape.half,
                stacked=pair.shape.stacked,
                gap=pair.shape.gap,
            )
        except ImageMagickError as error:
            log.error(f"Fail! {error}")
            target.unlink(missing_ok=True)
            first.replace(pair.original)
            return None
        finally:
            second.unlink(missing_ok=True)
        first.unlink()
        log.info("Success!")
        fetched = Fetched(target, pair.first.fetched.description)
        return replace(pair.first, fetched=fetched)
