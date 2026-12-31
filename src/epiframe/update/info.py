"""Makes the photo info of the photo change (:mod:`epiframe.photos.info`):
for the photo info stamp and the captions of the photos sent by the bot.

The details (the time taken, the GPS position) come from the photo index; a
photo not checked by the background indexing yet (or a file without a photo
of the index, ``epiframe test-convert``) is read itself. The caption is the
description (Drive, a plugin, an upload) or the image comment. What needs the
network (the place) or ImageMagick (the comment) is made only when the stamp
shows it (or a plugin with ``photo_info``: ``full``); the stamp leaves out
what its settings don't show.
"""

from pathlib import Path

from epiframe.config.property import ValueSource
from epiframe.core.logs import get_logger
from epiframe.photos import stamp as info_stamp
from epiframe.photos.details import read_details
from epiframe.photos.index import PhotoIndex
from epiframe.photos.info import PhotoInfo, caption_text
from epiframe.photos.model import Details, Photo
from epiframe.photos.places import PlaceNames
from epiframe.processing.imagemagick import ImageMagick, ImageMagickError

log = get_logger("update")


def stamp_info(  # noqa: PLR0913 - what the info is made of
    config: ValueSource,
    magick: ImageMagick,
    index: PhotoIndex,
    original: Path,
    *,
    photo: Photo | None = None,
    description: str = "",
    source: str = "",
    full: bool = False,
) -> PhotoInfo | None:
    """:func:`photo_info` of the photo change (``None``: it couldn't be made:
    logged, the photo is shown anyway)."""
    log.info("Getting photo info...")
    try:
        info = photo_info(
            config,
            magick,
            index,
            original,
            photo=photo,
            description=description,
            source=source,
            full=full,
        )
    except Exception as error:
        log.error(f"Fail! {error}")
        return None
    log.info("Success!")
    return info


def photo_info(  # noqa: PLR0913 - what the info is made of
    config: ValueSource,
    magick: ImageMagick,
    index: PhotoIndex,
    original: Path,
    *,
    photo: Photo | None = None,
    description: str = "",
    source: str = "",
    full: bool = False,
) -> PhotoInfo:
    """The info of the ``original`` file of ``photo`` (``description``: of its
    source; ``source``: its name for the bot): the date; the place and the image
    comment only when the stamp shows them or ``full``."""
    details = _details(index, original, photo, magick)
    wanted = _stamps(config, "info_place", full)
    place = _place(config, index, details) if wanted else ""
    text = description
    if not text and _stamps(config, "info_caption", full):
        text = _comment(magick, original)
    caption = caption_text(text, config.get("interval_mult_hotword"))
    return PhotoInfo(details.taken, place, caption, source=source)


def _stamps(config: ValueSource, part: str, full: bool = False) -> bool:
    """Whether ``part`` is wanted: ``full``, or the stamp shows it (the setting
    of it)."""
    if full:
        return True
    return info_stamp.is_on(config) and bool(config.getint(part))


def _place(config: ValueSource, index: PhotoIndex, details: Details) -> str:
    latitude, longitude = details.latitude, details.longitude
    if latitude is None or longitude is None:
        return ""
    return PlaceNames(index, config.get("language")).name(latitude, longitude)


def _details(
    index: PhotoIndex, original: Path, photo: Photo | None, magick: ImageMagick
) -> Details:
    known = index.details(photo) if photo is not None else None
    return known or read_details(str(original), magick)


def _comment(magick: ImageMagick, original: Path) -> str:
    try:
        return magick.comment(str(original))
    except ImageMagickError:
        return ""
