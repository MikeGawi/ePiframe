"""Makes the photo info of the photo change (:mod:`epiframe.photos.info`).

The details (the time taken, the GPS position) come from the photo index; a
photo not checked by the background indexing yet (or a file without a photo
of the index, ``epiframe test-convert``) is read itself. The caption is the
Drive description or the image comment.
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
) -> PhotoInfo | None:
    """:func:`photo_info` for the photo info stamp (``None``: off, or it
    couldn't be made: logged, the photo is shown anyway)."""
    if not info_stamp.is_on(config):
        return None
    log.info("Getting photo info...")
    try:
        info = photo_info(
            config, magick, index, original, photo=photo, description=description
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
) -> PhotoInfo:
    """The info of the ``original`` file of ``photo`` (``description``: its
    Drive description) that the settings want shown."""
    details = _details(index, original, photo, magick)
    taken = details.taken if config.getint("info_date") else None
    place = _place(config, index, details) if config.getint("info_place") else ""
    caption = ""
    if config.getint("info_caption"):
        text = description or _comment(magick, original)
        caption = caption_text(text, config.get("interval_mult_hotword"))
    return PhotoInfo(taken, place, caption)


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
