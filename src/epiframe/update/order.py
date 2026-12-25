"""Which photo comes next: the rules of the photo change and of the prefetch.

- The new photos first (``new_photos_first``): photos found after the first
  scan of their source and taken in the last :data:`NEW_DAYS` days, in the order
  they were found; they don't move the order of the others
  (:meth:`~epiframe.photos.index.PhotoIndex.mark_shown`).
- Else the order of the settings: random (no series: ``no_series_minutes``) or
  the next one in the sorting.

A cadence turn (the photos of a plugin source between the usual ones) is
random and gets no new photos first.
"""

from datetime import datetime, timedelta

from epiframe.config.property import ValueSource
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.sources.local import LOCAL_SOURCE
from epiframe.update.cadence import Turn

NEW_DAYS = 30  # a new photo was taken in so many last days
# their details are read after they are found: new once the time taken is known
UNREAD_SOURCES = frozenset({LOCAL_SOURCE})


def series_gap(config: ValueSource) -> timedelta | None:
    """The time between two photos of different series (``None``: off)."""
    minutes = config.getint("no_series_minutes")
    return timedelta(minutes=minutes) if minutes > 0 else None


def _since() -> datetime:
    return datetime.now() - timedelta(days=NEW_DAYS)


def is_new(config: ValueSource, index: PhotoIndex, photo: Photo) -> bool:
    """Whether ``photo`` is shown first as a new photo: then it doesn't move the
    order of the others (it isn't remembered as the last shown)."""
    return bool(config.getint("new_photos_first")) and index.is_new(
        photo, _since(), UNREAD_SOURCES
    )


def pick(
    config: ValueSource,
    index: PhotoIndex,
    turn: Turn,
    *,
    after: Photo | None,
    exclude: Photo | None,
) -> Photo | None:
    """The photo of ``turn`` after ``after`` (the order) that isn't ``exclude``
    (shown right before it); ``None`` for either: the photo on the frame or the
    last shown."""
    photo = _new_photo(config, index, turn, exclude)
    if photo is not None:
        return photo
    if not turn.usual or bool(config.getint("randomize")):
        return index.random_photo(
            turn.selection, exclude=exclude, apart=series_gap(config)
        )
    return index.next_photo(turn.selection, after=after)


def _new_photo(
    config: ValueSource, index: PhotoIndex, turn: Turn, exclude: Photo | None
) -> Photo | None:
    if not (turn.usual and bool(config.getint("new_photos_first"))):
        return None
    return index.new_photo(turn.selection, _since(), UNREAD_SOURCES, exclude=exclude)
