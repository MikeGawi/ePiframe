"""Details of a photo: the time it was taken, its upright size and its place.

Local photos are read from their files by the background indexing (``epiframe
index``, at the lowest priority, a chunk at a time): reading every file at a photo
change would take far too long on a Raspberry Pi Zero. Pillow reads only the
headers (no pixels); a file it can't open (HEIC, most RAW formats) is asked of
ImageMagick with ``-ping``, one short process per file. Drive photos get theirs
from the metadata of the listing (``imageMediaMetadata``), plugin sources may give
them with their photos.

EXIF times are wall-clock times without a time zone, like the times of the index.
A file without the data (or unreadable) has empty details: the photo then keeps
the time of its file.
"""

import math
from collections.abc import Iterable, Sequence
from contextlib import suppress
from datetime import datetime
from fractions import Fraction
from typing import Protocol, SupportsFloat

from PIL import Image

from epiframe.photos.model import Details

EXIF_TIME_FORMAT = "%Y:%m:%d %H:%M:%S"
# a camera without its clock set writes e.g. "0000:00:00 00:00:00" or 1904
EARLIEST_YEAR = 1826  # the oldest surviving photograph
ORIENTATION = 0x0112
EXIF_IFD = 0x8769
GPS_IFD = 0x8825
# DateTimeOriginal, then DateTimeDigitized (DateTime of IFD0 is the time of the
# last change of the file, as its modification time: not used)
DATE_TAGS = (0x9003, 0x9004)
LATITUDE_REF, LATITUDE, LONGITUDE_REF, LONGITUDE = 1, 2, 3, 4
# EXIF orientations of a photo stored turned by 90 or 270 degrees
TURNED = frozenset({5, 6, 7, 8})
# details asked of ImageMagick, separated by "|"
MAGICK_PATTERN = "|".join(
    (
        "%w",
        "%h",
        "%[EXIF:Orientation]",
        "%[EXIF:DateTimeOriginal]",
        "%[EXIF:DateTimeDigitized]",
        "%[EXIF:GPSLatitudeRef]",
        "%[EXIF:GPSLatitude]",
        "%[EXIF:GPSLongitudeRef]",
        "%[EXIF:GPSLongitude]",
    )
)


class Pinger(Protocol):
    """What is needed of :class:`~epiframe.processing.imagemagick.ImageMagick`."""

    def ping(self, file: str, pattern: str) -> str: ...


def exif_time(value: object) -> datetime | None:
    """An EXIF time (``2024:05:01 10:00:00``); ``None`` when missing or invalid."""
    if not isinstance(value, str | bytes):
        return None
    text = value.decode(errors="replace") if isinstance(value, bytes) else value
    try:
        taken = datetime.strptime(text.strip("\x00 ")[:19], EXIF_TIME_FORMAT)
    except ValueError:
        return None
    return taken if taken.year >= EARLIEST_YEAR else None


def upright(width: int, height: int, orientation: object) -> tuple[int, int]:
    """The size of the photo turned upright by its EXIF orientation."""
    return (height, width) if orientation in TURNED else (width, height)


def coordinate(
    parts: Iterable[SupportsFloat] | None, reference: object
) -> float | None:
    """Degrees of an EXIF GPS coordinate (degrees, minutes, seconds); negative
    for the south and the west; ``None`` when missing or invalid."""
    if parts is None:
        return None
    try:
        degrees, minutes, seconds = map(float, parts)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    value = degrees + minutes / 60 + seconds / 3600
    return _sign(reference) * value if math.isfinite(value) else None


def _sign(reference: object) -> int:
    """-1 for the south and the west."""
    return -1 if str(reference).strip().upper() in ("S", "W") else 1


def place(
    latitude: float | None, longitude: float | None
) -> tuple[float | None, float | None]:
    """Both coordinates, or none: out of range or exactly 0, 0 (written by
    devices without a fix) is no place."""
    if latitude is None or longitude is None or not _valid(latitude, longitude):
        return None, None
    return latitude, longitude


def _valid(latitude: float, longitude: float) -> bool:
    return (
        abs(latitude) <= 90
        and abs(longitude) <= 180
        and (latitude, longitude) != (0, 0)
    )


def _first(times: Iterable[datetime | None]) -> datetime | None:
    return next((time for time in times if time is not None), None)


def read_with_pillow(path: str) -> Details:
    """The details of ``path`` from its headers; raises when Pillow can't open it."""
    with Image.open(path) as image:
        # the method of Image itself: a PNG's own would decode the pixels to find
        # an EXIF block stored after them
        exif = Image.Image.getexif(image)
        width, height = upright(*image.size, exif.get(ORIENTATION))
        inner = exif.get_ifd(EXIF_IFD)
        gps = exif.get_ifd(GPS_IFD)
    latitude, longitude = place(
        coordinate(gps.get(LATITUDE), gps.get(LATITUDE_REF)),
        coordinate(gps.get(LONGITUDE), gps.get(LONGITUDE_REF)),
    )
    taken = _first(exif_time(inner.get(tag)) for tag in DATE_TAGS)
    return Details(taken, width, height, latitude, longitude)


def _rationals(text: str) -> Sequence[Fraction] | None:
    """ImageMagick's text of an EXIF coordinate: ``50/1, 3/1, 1234/100``."""
    try:
        return [Fraction(part.strip()) for part in text.split(",")]
    except (ValueError, ZeroDivisionError):
        return None


def read_with_magick(path: str, magick: Pinger) -> Details:
    """The details of ``path`` read by ImageMagick (``-ping``); raises its error."""
    parts = magick.ping(path, MAGICK_PATTERN).split("|")
    if len(parts) != MAGICK_PATTERN.count("|") + 1:
        return Details()
    width, height, orientation, original, digitized, *gps = parts
    size = _magick_size(width, height, orientation)
    latitude, longitude = place(
        coordinate(_rationals(gps[1]), gps[0]),
        coordinate(_rationals(gps[3]), gps[2]),
    )
    taken = _first(exif_time(value) for value in (original, digitized))
    return Details(taken, *size, latitude, longitude)


def _magick_size(
    width: str, height: str, orientation: str
) -> tuple[int | None, int | None]:
    try:
        return upright(int(width), int(height), int(orientation or 1))
    except ValueError:
        return None, None


def read_details(path: str, magick: Pinger | None = None) -> Details:
    """The details of the photo file ``path`` (empty when it can't be read)."""
    # any damaged or unknown file: the next reader, then no details
    with suppress(Exception):
        return read_with_pillow(path)
    if magick is not None:
        with suppress(Exception):
            return read_with_magick(path, magick)
    return Details()
