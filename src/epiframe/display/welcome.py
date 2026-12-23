"""The welcome screen: what a new frame, or one without photos, shows.

It has the address of the WebUI, also as a QR code, and where to put the photos,
and it shows that the display works. ``epiframe prepare --welcome`` makes it the
converted photo, so the service shows it like a photo
(:mod:`epiframe.service.welcome` says when).
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from PIL import Image, ImageDraw

from epiframe.config.property import ValueSource
from epiframe.core.network import ANY_ADDRESSES, network_address, url
from epiframe.display.pattern import Box, fit_text
from epiframe.processing.orientation import Orientation, SafeMargins

TITLE = "Welcome to ePiframe"
OPEN = "Open the address in a browser or scan the code"
NO_NETWORK = "No network yet: connect the frame to it"
WEB_OFF = "For the settings in a browser: use_web=1 in config.cfg"
PHOTOS = "Photos: {}"
CERTIFICATE = "Certificate SHA-256 {}"
NO_FOLDER = "Photos: choose their source in the settings"
QUIET = 4  # modules of white around a QR code (its standard)
MIN_MODULE = 2  # pixels: smaller ones can't be scanned

Probe = Callable[[], str | None]


@dataclass(frozen=True)
class Welcome:
    """What the screen says; ``address``: of the WebUI (empty: none)."""

    address: str
    lines: tuple[str, ...]

    @classmethod
    def from_config(cls, config: ValueSource, probe: Probe = network_address) -> Self:
        folder = str(Path(config.get("local_path")).absolute())
        photos = PHOTOS.format(folder) if config.getint("use_local") else NO_FOLDER
        if not config.getint("use_web"):
            return cls("", (WEB_OFF, photos))
        address = _address(config, probe)
        first = OPEN if address else NO_NETWORK
        return cls(address, (first, *_certificate(config), photos))


def _address(config: ValueSource, probe: Probe) -> str:
    """The address of the WebUI, empty without a network."""
    host = config.get("web_host")
    found = probe() if host in ANY_ADDRESSES else host
    if not found:
        return ""
    # browsers don't need the usual port: shorter to type, a smaller code
    if config.getint("web_https"):
        port = config.getint("web_https_port")
        return url(found, port, "https").replace(":443/", "/")
    return url(found, config.getint("web_port")).replace(":80/", "/")


def _certificate(config: ValueSource) -> tuple[str, ...]:
    """The start of the fingerprint of the self-signed certificate (the browser
    shows it with its warning)."""
    if not config.getint("web_https") or config.get("web_certificate"):
        return ()
    from epiframe.core import certificate  # noqa: PLC0415 - only for HTTPS

    found = certificate.fingerprint(certificate.self_signed().certificate)
    return (CERTIFICATE.format(certificate.short(found)),) if found else ()


def welcome_image(
    welcome: Welcome, size: tuple[int, int], orientation: Orientation, safe: SafeMargins
) -> Image.Image:
    """The picture for a display of ``size`` (stored orientation), turned the way
    the photos are stored, inside the ``safe`` area."""
    image = orientation.upright(Image.new("RGB", size, "white"))
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"  # no gray edges: they would be dithered
    area = safe.bounds(image.size, max(min(image.size) // 24, 4))
    texts = [TITLE, *filter(None, [welcome.address]), *welcome.lines]
    _texts(draw, _with_code(draw, area, welcome.address), texts)
    return orientation.stored(image)


def _texts(draw: ImageDraw.ImageDraw, box: Box, texts: list[str]) -> None:
    """One under another, each as big as it fits."""
    left, top, right, bottom = box
    row = (bottom - top) // len(texts)
    for index, text in enumerate(texts):
        start = top + index * row
        fit_text(draw, (left, start, right, start + row), text)


def _with_code(draw: ImageDraw.ImageDraw, area: Box, address: str) -> Box:
    """Draw the QR code of ``address`` at the left (a vertical display: at the
    bottom) of ``area``; what is left for the texts."""
    left, top, right, bottom = area
    width, height = right - left, bottom - top
    wide = width >= height
    modules = _modules(address)
    side = min(height, width * 2 // 5) if wide else min(width, height // 2)
    pixels = side // (len(modules) + 2 * QUIET)
    if not modules or pixels < MIN_MODULE:
        return area
    if wide:
        _code(draw, (left, top + (height - side) // 2), side, modules)
        return left + side, top, right, bottom
    _code(draw, (left + (width - side) // 2, bottom - side), side, modules)
    return left, top, right, bottom - side


def _modules(address: str) -> list[bytes]:
    """The rows of the QR code (1: black), none without an address."""
    if not address:
        return []
    import segno  # noqa: PLC0415 - loaded when needed (start time on a Pi Zero)

    return [bytes(row) for row in segno.make(address, micro=False).matrix]


def _code(
    draw: ImageDraw.ImageDraw, corner: tuple[int, int], side: int, modules: list[bytes]
) -> None:
    pixels = side // (len(modules) + 2 * QUIET)
    margin = (side - pixels * len(modules)) // 2
    for row, line in enumerate(modules):
        for column, black in enumerate(line):
            if black:
                x = corner[0] + margin + column * pixels
                y = corner[1] + margin + row * pixels
                draw.rectangle((x, y, x + pixels - 1, y + pixels - 1), fill="black")
