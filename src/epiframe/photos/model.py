"""A photo known to the index."""

from dataclasses import dataclass, field
from datetime import datetime


def local_time(value: datetime) -> datetime:
    """Return ``value`` as naive local time, whole seconds.

    Photos are compared by their wall-clock time (like EXIF dates); aware values
    are converted to the local time zone first.
    """
    if value.tzinfo is not None:
        value = value.astimezone().replace(tzinfo=None)
    return value.replace(microsecond=0)


@dataclass(frozen=True)
class Details:
    """What is known of a photo besides its file; every part is optional.

    ``width`` and ``height`` are those of the upright photo (its EXIF orientation
    applied); ``latitude`` and ``longitude`` are degrees (south and west negative).
    """

    taken: datetime | None = None
    width: int | None = None
    height: int | None = None
    latitude: float | None = None
    longitude: float | None = None

    def __post_init__(self) -> None:
        if self.taken is not None:
            object.__setattr__(self, "taken", local_time(self.taken))

    @property
    def portrait(self) -> bool | None:
        """Higher than wide (``None``: the size is unknown)."""
        if not self.width or not self.height:
            return None
        return self.height > self.width


@dataclass(frozen=True)
class Photo:
    """A photo of a source.

    ``id`` is unique within ``source`` (the file path for local photos, the file id
    for remote ones); ``source`` is ``"Local"`` or a plugin's ``SOURCE``.
    ``created`` is the time of this version of the file (its modification time,
    for Drive the EXIF time when there is one): a new time is a changed file.
    ``details`` are what the source knows of the photo (``None``: not read yet;
    local photos get theirs from the background indexing); they don't take part
    in comparisons.
    """

    id: str
    source: str
    created: datetime
    details: Details | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "created", local_time(self.created))
