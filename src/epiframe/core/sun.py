"""Sunrise and sunset, calculated without the internet.

The sunrise equation (https://en.wikipedia.org/wiki/Sunrise_equation): right to a
few minutes.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from math import acos, asin, cos, degrees, radians, sin

NOON_2000 = datetime(2000, 1, 1, 12, tzinfo=UTC)
LEAP_SECONDS = 0.0008  # of a day
HORIZON = -0.833  # degrees: the top of the sun on the horizon, with the refraction
AXIAL_TILT = 23.4397
PERIHELION = 102.9372
MAX_LATITUDE, MAX_LONGITUDE = 90, 180


@dataclass(frozen=True)
class Place:
    """Coordinates in degrees (north and east are positive)."""

    latitude: float
    longitude: float

    @classmethod
    def from_strings(cls, latitude: str, longitude: str) -> "Place":
        """Raise ``ValueError`` without valid coordinates."""
        place = cls(float(latitude), float(longitude))
        if (
            abs(place.latitude) <= MAX_LATITUDE
            and abs(place.longitude) <= MAX_LONGITUDE
        ):
            return place
        raise ValueError(f"No such place: {latitude}, {longitude}")


def sun_hours(day: date, place: Place) -> tuple[datetime, datetime]:
    """The sunrise and the sunset of ``day`` at ``place`` (UTC). Both are the noon
    when the sun doesn't rise, half a day around it when it doesn't set."""
    days = (day - NOON_2000.date()).days + LEAP_SECONDS - place.longitude / 360
    anomaly = radians((357.5291 + 0.98560028 * days) % 360)
    center = 1.9148 * sin(anomaly) + 0.02 * sin(2 * anomaly) + 0.0003 * sin(3 * anomaly)
    longitude = radians((degrees(anomaly) + center + 180 + PERIHELION) % 360)
    noon = days + 0.0053 * sin(anomaly) - 0.0069 * sin(2 * longitude)
    half = _half_day(radians(place.latitude), longitude)
    return (
        NOON_2000 + timedelta(days=noon - half),
        NOON_2000 + timedelta(days=noon + half),
    )


def _half_day(latitude: float, sun_longitude: float) -> float:
    """The time from the sunrise to the noon, in days (0 to 0.5)."""
    declination = asin(sin(sun_longitude) * sin(radians(AXIAL_TILT)))
    cosine = (sin(radians(HORIZON)) - sin(latitude) * sin(declination)) / (
        cos(latitude) * cos(declination)
    )
    return acos(min(max(cosine, -1), 1)) / radians(360)
