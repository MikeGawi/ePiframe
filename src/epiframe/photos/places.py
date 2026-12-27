"""Names of the places where the photos were taken, for the photo info stamp.

Reverse geocoding by Nominatim of OpenStreetMap (place names © OpenStreetMap
contributors, ODbL). Its usage policy: at most one request a second, an own
User-Agent, the results kept. The position is rounded to :data:`PRECISION`
before it is sent; the names are kept in the photo index for each rounded
position and language (a place with no name too), so a place is asked for
once. A failed request is not kept: the place is asked for again the next time
a photo of it is shown.
"""

import time
from collections.abc import Callable
from typing import Any, Protocol

import requests

from epiframe.core.logs import get_logger
from epiframe.version import VERSION

URL = "https://nominatim.openstreetmap.org/reverse"
USER_AGENT = f"ePiframe/{VERSION} (+https://github.com/MikeGawi/ePiframe)"
TIMEOUT = 5  # seconds: the photo change waits for it
INTERVAL = 1.0  # seconds between two requests (the usage policy)
ZOOM = 14  # the detail of the answer: the village or the part of the town
PRECISION = 1000  # positions rounded to 1/1000 of a degree (about 100 m)
# the parts of the address that name the place, the most exact first
LOCALITIES = (
    "village",
    "town",
    "city",
    "hamlet",
    "municipality",
    "suburb",
    "county",
    "state",
)

log = get_logger("update")


class PlaceCache(Protocol):
    def place(self, latitude: int, longitude: int, language: str) -> str | None: ...

    def set_place(
        self, latitude: int, longitude: int, language: str, name: str
    ) -> None: ...


class PlaceNames:
    """Names of places in ``language`` (e.g. ``pl``), kept in ``cache``."""

    _last = -INTERVAL  # monotonic time of the last request of the process

    def __init__(
        self,
        cache: PlaceCache,
        language: str,
        get: Callable[..., requests.Response] = requests.get,
    ) -> None:
        self.cache = cache
        self.language = language
        self.get = get
        self.clock: Callable[[], float] = time.monotonic
        self.sleep: Callable[[float], None] = time.sleep

    def name(self, latitude: float, longitude: float) -> str:
        """The name of the place, e.g. ``Kraków, Polska`` (empty: unknown)."""
        key = round(latitude * PRECISION), round(longitude * PRECISION)
        kept = self.cache.place(*key, self.language)
        if kept is not None:
            return kept
        try:
            name = self._ask(*key)
        except (requests.RequestException, ValueError) as error:
            log.warning(f"The place of the photo couldn't be found: {error}")
            return ""
        self.cache.set_place(*key, self.language, name)
        return name

    def _ask(self, latitude: int, longitude: int) -> str:
        wait = PlaceNames._last + INTERVAL - self.clock()
        if wait > 0:
            self.sleep(wait)
        PlaceNames._last = self.clock()
        response = self.get(
            URL,
            params={
                "format": "jsonv2",
                "lat": f"{latitude / PRECISION:.3f}",
                "lon": f"{longitude / PRECISION:.3f}",
                "zoom": ZOOM,
                "addressdetails": 1,
                "accept-language": self.language,
            },
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        return place_name(response.json())


def place_name(data: Any) -> str:
    """The name of the place in a Nominatim answer: the village, town or city
    and the country (empty: no place there, e.g. the sea)."""
    if not isinstance(data, dict) or "error" in data:
        return ""
    return _name(data.get("address"))


def _name(address: object) -> str:
    if not isinstance(address, dict):
        raise ValueError("Unexpected answer of the place names service")
    parts = [_locality(address), address.get("country", "")]
    return ", ".join(dict.fromkeys(part for part in parts if part))


def _locality(address: dict[str, Any]) -> str:
    return next((address[key] for key in LOCALITIES if address.get(key)), "")
