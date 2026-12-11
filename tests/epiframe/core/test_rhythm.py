from datetime import datetime, time

import pytest

from epiframe.core.rhythm import AtTimes, parse_times
from epiframe.core.schedule import WeeklySchedule

WORK = WeeklySchedule.from_strings(
    ["8:00", "8:00", "-", "8:00", "8:00", "8:00", "8:00"], ["20:00"] * 7
)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """Local time in December 2026 (the 7th is a Monday)."""
    return datetime(2026, 12, day, hour, minute).astimezone()


@pytest.mark.parametrize(
    ("text", "times"),
    [
        ("", ()),
        (" ", ()),
        ("7:00", (time(7),)),
        ("19:00, 7:00,7:00", (time(7), time(19))),
        ("*:15", tuple(time(hour, 15) for hour in range(24))),
        ("0:00,0:03", (time(0), time(0, 3))),
    ],
)
def test_parse_times(text: str, times: tuple[time, ...]) -> None:
    assert parse_times(text) == times


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("7", "does not match"),
        ("7:00,", "does not match"),
        ("*:60", "minute must be in"),
        ("25:00", "does not match"),
        ("7:00,7:02", "3 minutes"),
        ("23:59,0:01", "3 minutes"),  # around midnight
        ("*:00,12:01", "3 minutes"),
    ],
)
def test_wrong_times(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_times(text)


@pytest.mark.parametrize(
    ("text", "multiplier", "changed", "expected"),
    [
        ("*:00", 1, at(7, 12, 30), at(7, 13)),
        ("*:00", 1, at(7, 12), at(7, 13)),  # not the same time again
        ("*:00", 3, at(7, 12, 30), at(7, 15)),
        ("*:00", 1, at(7, 19, 1), at(8, 8)),  # out of the working hours: skipped
        ("9:00,18:00", 1, at(7, 10), at(7, 18)),
        ("9:00", 1, at(8, 10), at(10, 9)),  # Wednesday is a day off
        ("9:00", 6, at(8, 10), at(15, 9)),
        ("6:00", 1, at(8, 10), None),
    ],
)
def test_after_photo(
    text: str, multiplier: int, changed: datetime, expected: datetime | None
) -> None:
    rhythm = AtTimes(parse_times(text), WORK, multiplier)

    assert rhythm.after_photo(changed) == expected


def test_next_ignores_the_multiplier() -> None:
    assert AtTimes(parse_times("9:00"), WORK, 3).next(at(7, 21)) == at(8, 9)
