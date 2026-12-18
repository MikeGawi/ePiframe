"""Downloads the image of an address for the temporary content.

Only ``http`` and ``https``, at most :data:`MAX_BYTES` within :data:`TIMEOUT`
seconds, and only an image Pillow can open (JPEG, PNG, GIF, WebP, BMP): the
file is checked before the update process converts it. The address may be in
the home network (a Home Assistant snapshot): only users with the control level
can ask for it.
"""

import io
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image

from epiframe.temporary.model import ORIGINAL_NAME

TIMEOUT = 15  # seconds
MAX_BYTES = 10 * 1024 * 1024
CHUNK = 64 * 1024
FORMATS = {"JPEG": "jpg", "PNG": "png", "GIF": "gif", "WEBP": "webp", "BMP": "bmp"}
SCHEMES = ("http", "https")


class DownloadError(Exception):
    """The image can't be used (says why)."""


def download_image(url: str, folder: Path) -> Path:
    """Save the image of ``url`` in ``folder`` (``temporary_original`` with its
    extension, the previous one removed); return the file."""
    if urlsplit(url).scheme.lower() not in SCHEMES or not urlsplit(url).netloc:
        raise DownloadError(f"Not an http or https address: {url}")
    data = _get(url)
    extension = _extension(data)
    for old in folder.glob(f"{ORIGINAL_NAME}.*"):
        old.unlink(missing_ok=True)
    file = folder / f"{ORIGINAL_NAME}.{extension}"
    file.write_bytes(data)
    return file


def _get(url: str) -> bytes:
    try:
        with requests.get(url, timeout=TIMEOUT, stream=True) as response:
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_content(CHUNK):
                data += chunk
                if len(data) > MAX_BYTES:
                    raise DownloadError(
                        f"The image is bigger than {MAX_BYTES // 1024 // 1024} MB"
                    )
    except requests.RequestException as error:
        raise DownloadError(f"Can't download the image: {error}") from error
    return bytes(data)


def _extension(data: bytes) -> str:
    try:
        with Image.open(io.BytesIO(data)) as image:
            image_format = image.format or ""
            image.verify()
    except Exception as error:  # Pillow raises many kinds for broken data
        raise DownloadError(f"Not an image: {error}") from error
    if image_format not in FORMATS:
        raise DownloadError(f"Unsupported image type: {image_format}")
    return FORMATS[image_format]
