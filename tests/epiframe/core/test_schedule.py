from collections.abc import Callable
from datetime import date, datetime, timedelta

import pytest

from epiframe.core import schedule as schedule_module
from epiframe.core.schedule import (
    ClockTime,
    SunTime,
    WeeklySchedule,
    parse_time,
    verify,
)
from epiframe.core.sun import Place

# 2026-11-23 is a Monday
MONDAY = datetime(2026, 11, 23)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """Local time on the given weekday (0 = Monday) of the test week."""
    return MONDAY + timedelta(days=day, hours=hour, minutes=minute)


def week(*values: str) -> list[str]:
    """Seven values: the given ones from Monday on, the rest repeat the last one."""
    return [*values, *[values[-1]] * (7 - len(values))]


def schedule(starts: list[str], stops: list[str]) -> WeeklySchedule:
    return WeeklySchedule.from_strings(starts, stops)


def test_parse_time() -> None:
    assert parse_time("5:30") == ClockTime(timedelta(hours=5, minutes=30))
    assert parse_time(" 23:59 ") == ClockTime(timedelta(hours=23, minutes=59))
    assert parse_time("-") is None
    assert parse_time("Sunrise") == SunTime("sunrise")
    assert parse_time("sunset + 1:30") == SunTime("sunset", timedelta(minutes=90))
    assert parse_time("sunrise-0:15") == SunTime("sunrise", -timedelta(minutes=15))
    for invalid in ("01:59:11", "24:00", "x", "", "sunrise+30", "sunset+25:00"):
        with pytest.raises(ValueError, match=r"does not match format|unconverted"):
            parse_time(invalid)


def test_from_strings_needs_seven_days() -> None:
    with pytest.raises(ValueError, match="7 values"):
        schedule(["5:30"] * 6, ["23:30"] * 7)


def test_verify_config_values() -> None:
    half_past_five, sunset = ",".join(["5:30"] * 7), ",".join(["sunset"] * 7)
    verify([half_past_five, ",".join(["23:30"] * 7), "", ""])
    verify([half_past_five, ",".join(["1:00"] * 7), "", ""])  # past midnight
    verify([half_past_five, sunset, "52.23", "21.01"])
    with pytest.raises(ValueError, match="7 values"):
        verify(["5:30", "23:30", "", ""])
    for latitude, longitude in (("", ""), ("52", ""), ("x", "1"), ("91", "1")):
        with pytest.raises(ValueError, match="need the latitude and the longitude"):
            verify([half_past_five, sunset, latitude, longitude])


DAILY = schedule(week("8:00"), week("22:00"))


@pytest.mark.parametrize(
    ("now", "active"),
    [
        (at(0, 7, 59), False),
        (at(0, 8), True),
        (at(0, 12), True),
        (at(0, 22), False),
        (at(6, 23), False),
    ],
)
def test_is_active_daily(now: datetime, active: bool) -> None:
    assert DAILY.is_active(now) is active


def test_is_active_day_off() -> None:
    days_off = schedule(week("8:00", "-"), week("22:00", "-"))

    assert days_off.is_active(at(0, 12)) is True
    assert days_off.is_active(at(1, 12)) is False
    # 1.x worked after midnight of a day off without a stop
    assert days_off.is_active(at(7, 3)) is False


@pytest.mark.parametrize(
    ("now", "active"),
    [
        (at(1, 17, 59), False),
        (at(1, 18), True),
        (at(1, 23, 59), True),
        (at(2, 0, 59), True),  # still the work of the day before
        (at(2, 1), False),
        (at(0, 0, 30), False),  # Sunday is a day off
        (at(6, 0, 30), True),  # since Saturday
        (at(6, 20), False),
    ],
)
def test_is_active_past_midnight(now: datetime, active: bool) -> None:
    evenings = schedule(["18:00"] * 6 + ["-"], week("1:00"))

    assert evenings.is_active(now) is active


def test_stop_at_midnight() -> None:
    until_midnight = schedule(week("8:00"), week("0:00"))

    assert until_midnight.is_active(at(0, 23, 59)) is True
    assert until_midnight.is_active(at(1, 0)) is False


def test_the_same_start_and_stop_is_a_day_off() -> None:
    empty = schedule(["8:00"] * 7, ["8:00"] + ["20:00"] * 6)

    assert empty.is_active(at(0, 12)) is False
    assert empty.next_start(at(0, 1)).replace(tzinfo=None) == at(1, 8)


def test_next_start_after_midnight() -> None:
    evenings = schedule(week("18:00"), week("1:00"))

    assert evenings.next_start(at(1, 3)).replace(tzinfo=None) == at(1, 18)


def test_is_active_overnight() -> None:
    # Friday has no stop time: the frame works until Saturday's start
    overnight = schedule(week("8:00"), ["22:00"] * 4 + ["-", "22:00", "22:00"])

    assert overnight.is_active(at(4, 23)) is True  # Friday night
    assert overnight.is_active(at(5, 3)) is True  # Saturday before start
    assert overnight.is_active(at(5, 23)) is False  # Saturday after stop
    # 1.x looked at the day before yesterday here (Thursday stops at 22:00)
    assert overnight.is_active(at(6, 3)) is False  # Sunday before start


def test_is_active_sunday_night_into_monday() -> None:
    overnight = schedule(week("8:00"), ["22:00"] * 6 + ["-"])

    assert overnight.is_active(at(7, 3)) is True  # next Monday, 3:00


def test_is_active_uses_current_time() -> None:
    always = schedule(week("0:00"), week("-"))

    assert always.is_active() is True


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (at(0, 6), at(0, 8)),  # later today
        (at(0, 23), at(1, 8)),  # tomorrow
        (at(6, 23), at(7, 8)),  # over the week boundary
    ],
)
def test_next_start_daily(now: datetime, expected: datetime) -> None:
    result = DAILY.next_start(now)

    assert result.tzinfo is not None
    assert result.replace(tzinfo=None) == expected


def test_next_start_uses_the_start_of_that_day() -> None:
    # 1.x took today's start time for tomorrow
    varied = schedule(
        ["8:00", "10:30", "8:00", "8:00", "8:00", "8:00", "8:00"], week("22:00")
    )

    assert varied.next_start(at(0, 23)).replace(tzinfo=None) == at(1, 10, 30)


def test_next_start_skips_days_off() -> None:
    only_wednesday = schedule(["-", "-", "9:15", "-", "-", "-", "-"], week("-"))

    assert only_wednesday.next_start(at(0, 12)).replace(tzinfo=None) == at(2, 9, 15)
    # passed this week: next week
    assert only_wednesday.next_start(at(2, 10)).replace(tzinfo=None) == at(9, 9, 15)


def test_next_start_without_start_times() -> None:
    never = schedule(week("-"), week("-"))

    with pytest.raises(ValueError, match="No start time"):
        never.next_start(at(0, 12))
    assert never.is_active(at(0, 12)) is False


def test_next_start_uses_current_time() -> None:
    assert DAILY.next_start() > datetime.now().astimezone()


# --------------------------------------------------------------------- the sun

Sun = Callable[[datetime, datetime], None]


@pytest.fixture
def sun(monkeypatch: pytest.MonkeyPatch) -> Sun:
    """Sets the sunrise and the sunset of every day (the local times of Monday)."""

    def fake(sunrise: datetime, sunset: datetime) -> None:
        def hours(day: date, place: Place) -> tuple[datetime, datetime]:
            assert place == Place(52.23, 21.01)
            shift = day - MONDAY.date()
            return (sunrise + shift).astimezone(), (sunset + shift).astimezone()

        monkeypatch.setattr(schedule_module, "sun_hours", hours)

    return fake


def by_the_sun(start: str, stop: str) -> WeeklySchedule:
    return WeeklySchedule.from_strings(week(start), week(stop), ("52.23", "21.01"))


def test_working_hours_by_the_sun(sun: Sun) -> None:
    sun(at(0, 7, 34) + timedelta(seconds=40), at(0, 15, 23))
    daylight = by_the_sun("sunrise", "sunset+1:00")

    assert daylight.is_active(at(0, 7, 33)) is False
    assert daylight.is_active(at(0, 7, 34)) is True
    assert daylight.is_active(at(0, 16, 22)) is True
    assert daylight.is_active(at(0, 16, 23)) is False
    assert daylight.next_start(at(0, 12)).replace(tzinfo=None) == at(1, 7, 34)


def test_night_by_the_sun(sun: Sun) -> None:
    sun(at(0, 7, 34), at(0, 15, 23))
    night = by_the_sun("sunset", "sunrise")

    assert night.is_active(at(1, 7)) is True
    assert night.is_active(at(1, 12)) is False
    assert night.is_active(at(1, 16)) is True


def test_no_stop_until_the_next_sunrise(sun: Sun) -> None:
    sun(at(0, 7, 34), at(0, 15, 23))
    always = by_the_sun("sunrise", "-")

    assert always.is_active(at(1, 3)) is True
    assert always.is_active(at(1, 8)) is True


def test_sun_moves_the_stop_before_the_start(sun: Sun) -> None:
    morning = by_the_sun("7:00", "sunrise+1:30")

    sun(at(0, 7, 34), at(0, 15, 23))
    assert morning.is_active(at(0, 9)) is True

    sun(at(0, 4, 15), at(0, 21))  # the summer: no work, not until the next day
    assert morning.is_active(at(0, 9)) is False
    with pytest.raises(ValueError, match="No start time"):
        morning.next_start(at(0, 1))


def test_polar_day_is_cut_to_the_day(sun: Sun) -> None:
    sun(at(0, 0) - timedelta(hours=1), at(1, 1))
    polar_day = by_the_sun("sunrise", "sunset")

    assert polar_day.is_active(at(0, 0)) is True
    assert polar_day.is_active(at(0, 23, 59)) is True
    assert polar_day.next_start(at(0, 12)).replace(tzinfo=None) == at(1, 0)


def test_sun_time_without_a_place() -> None:
    with pytest.raises(ValueError, match="need the latitude"):
        SunTime("sunset").on(MONDAY.date(), None)
