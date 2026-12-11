from datetime import UTC, date, datetime, timedelta

import pytest

from epiframe.core.sun import Place, sun_hours

WARSAW = Place(52.23, 21.01)
LONDON = Place(51.5, -0.12)
AUCKLAND = Place(-36.85, 174.76)
TROMSO = Place(69.65, 18.96)


@pytest.mark.parametrize(
    ("place", "day", "sunrise", "sunset"),
    [
        (LONDON, date(2026, 3, 20), (20, 6, 5), (20, 18, 13)),
        (WARSAW, date(2026, 6, 21), (21, 2, 14), (21, 19, 1)),
        (WARSAW, date(2026, 12, 11), (11, 6, 34), (11, 14, 23)),
        # the morning there is the evening of the day before in UTC
        (AUCKLAND, date(2026, 12, 11), (10, 16, 56), (11, 7, 33)),
    ],
)
def test_sun_hours(
    place: Place,
    day: date,
    sunrise: tuple[int, int, int],
    sunset: tuple[int, int, int],
) -> None:
    tolerance = timedelta(minutes=3)

    rise, down = sun_hours(day, place)

    for found, expected in ((rise, sunrise), (down, sunset)):
        wanted = datetime(day.year, day.month, *expected, tzinfo=UTC)
        assert abs(found - wanted) < tolerance


def test_polar_night_and_day() -> None:
    rise, down = sun_hours(date(2026, 12, 21), TROMSO)
    assert rise == down

    rise, down = sun_hours(date(2026, 6, 21), TROMSO)
    assert down - rise == timedelta(days=1)


@pytest.mark.parametrize(
    "coordinates", [("", ""), ("north", "1"), ("90.1", "0"), ("0", "-181")]
)
def test_wrong_coordinates(coordinates: tuple[str, str]) -> None:
    with pytest.raises(ValueError, match=r"No such place|could not convert"):
        Place.from_strings(*coordinates)


def test_coordinates() -> None:
    assert Place.from_strings("-36.85", "174.76") == AUCKLAND
