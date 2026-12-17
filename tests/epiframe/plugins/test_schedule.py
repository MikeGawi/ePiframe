from datetime import datetime, timedelta

import pytest

from epiframe.core.sun import Place, sun_hours
from epiframe.plugins.schedule import Schedule

# a winter day: sunrise ~6:45, sunset ~14:25 UTC in Warsaw
LAST = datetime(2026, 12, 15, 10, 0).astimezone()
WARSAW = Place(52.23, 21.01)


def test_every() -> None:
    schedule = Schedule(every=timedelta(hours=1))

    schedule.check()
    assert schedule.following(LAST) == LAST + timedelta(hours=1)


def test_at_times_of_the_day() -> None:
    schedule = Schedule(at=("0:00", "12:30"))

    assert schedule.following(LAST) == datetime(2026, 12, 15, 12, 30).astimezone()
    after = schedule.following(datetime(2026, 12, 15, 12, 30).astimezone())
    assert after == datetime(2026, 12, 16, 0, 0).astimezone()


def test_the_soonest_of_both() -> None:
    schedule = Schedule(every=timedelta(hours=6), at=("11:00",))

    assert schedule.following(LAST) == datetime(2026, 12, 15, 11).astimezone()
    assert schedule.following(LAST, WARSAW) == schedule.following(LAST)


def test_sun() -> None:
    sunset = Schedule(at=("sunset",)).following(LAST, WARSAW)
    later = Schedule(at=("sunset+1:00",)).following(LAST, WARSAW)

    # in any time zone of the tests: the first sunset after LAST, to the minute
    days = (LAST.date() + timedelta(days=number) for number in (-1, 0, 1))
    expected = min(
        sun for sun in (sun_hours(day, WARSAW)[1] for day in days) if sun > LAST
    )
    assert sunset is not None
    assert abs(sunset - expected) < timedelta(minutes=1)
    assert later == sunset + timedelta(hours=1)


def test_sun_shifted_into_the_day_before() -> None:
    # sunrise - 12:00 is the evening before: the next one is tonight's
    found = Schedule(at=("sunrise-12:00",)).following(LAST, WARSAW)

    assert found is not None
    assert LAST < found < LAST + timedelta(days=1)


def test_sun_needs_the_place() -> None:
    with pytest.raises(ValueError, match="latitude and the longitude"):
        Schedule(at=("sunset",)).following(LAST)


@pytest.mark.parametrize(
    ("schedule", "message"),
    [
        (Schedule(), "needs 'every' or 'at'"),
        (Schedule(every=timedelta(seconds=30)), "too often"),
        (Schedule(at=("25:00",)), "does not match format"),
        (Schedule(at=("-",)), "No time of the day"),
    ],
)
def test_wrong(schedule: Schedule, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        schedule.check()


def test_empty_has_no_following() -> None:
    assert Schedule().following(LAST) is None
