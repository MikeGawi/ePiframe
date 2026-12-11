from datetime import datetime, timedelta
from pathlib import Path

import pytest

from epiframe.core.rhythm import AtTimes, ByInterval, parse_times
from epiframe.core.schedule import WeeklySchedule
from epiframe.service.timetable import Timetable

# Wednesday
NOON = datetime(2026, 11, 25, 12).astimezone()
HOUR, MINUTE = timedelta(hours=1), timedelta(minutes=1)
INTERVAL = 10 * MINUTE
DAILY = WeeklySchedule.from_strings(["8:00"] * 7, ["20:00"] * 7)
NEVER = WeeklySchedule.from_strings(["-"] * 7, ["-"] * 7)
RHYTHM = ByInterval(INTERVAL, DAILY)


@pytest.fixture
def timetable(tmp_path: Path) -> Timetable:
    return Timetable(tmp_path / "schedule.json")


def test_the_last_change_is_kept(timetable: Timetable) -> None:
    timetable.photo_changed(NOON)

    another = Timetable(timetable.path)
    another.load()

    assert another.changed == NOON


def test_forget(timetable: Timetable) -> None:
    timetable.photo_changed(NOON)

    timetable.forget()

    another = Timetable(timetable.path)
    another.load()
    assert another.changed is None


@pytest.mark.parametrize(
    "text", [None, "", "[]", "{}", '{"changed": "x"}', '{"changed": 1e99}']
)
def test_no_or_damaged_file(timetable: Timetable, text: str | None) -> None:
    if text is not None:
        timetable.path.write_text(text)
    timetable.changed = NOON

    timetable.load()

    assert timetable.changed is None


def test_unwritable_file(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    Timetable(tmp_path / "missing" / "schedule.json").photo_changed(NOON)

    assert "Can't save the time of the photo change" in caplog.text


@pytest.mark.parametrize(
    ("changed", "now", "expected"),
    [
        (None, NOON, NOON),  # no photo yet: due
        (NOON, NOON + MINUTE, NOON + INTERVAL),
        (NOON, NOON + INTERVAL, NOON + INTERVAL),
        (NOON, NOON + HOUR, NOON + INTERVAL),  # overdue (the frame was off)
        # the stop of the working hours is sooner
        (NOON + 7.9 * HOUR, NOON + 7.95 * HOUR, NOON + 20 * HOUR),
        # due at night, or overdue since the evening: at the start
        (NOON + 7 * HOUR, NOON + 9 * HOUR, NOON + 20 * HOUR),
        (None, NOON + 9 * HOUR, NOON + 20 * HOUR),
    ],
)
def test_following(
    timetable: Timetable, changed: datetime | None, now: datetime, expected: datetime
) -> None:
    timetable.changed = changed

    assert timetable.following(now, RHYTHM, DAILY) == expected


def test_following_never(timetable: Timetable) -> None:
    assert timetable.following(NOON, ByInterval(INTERVAL, NEVER), NEVER) is None


def test_not_before_the_earliest_time(timetable: Timetable) -> None:
    timetable.wait(NOON, MINUTE)

    assert timetable.following(NOON, RHYTHM, DAILY) == NOON + MINUTE

    timetable.changed = NOON
    assert timetable.following(NOON, RHYTHM, DAILY) == NOON + INTERVAL


def test_clock_set_back(timetable: Timetable) -> None:
    timetable.changed = NOON + 5 * HOUR
    timetable.wait(NOON + 5 * HOUR, MINUTE)

    # an interval from now, not 5 hours and an interval
    assert timetable.following(NOON, RHYTHM, DAILY) == NOON + INTERVAL
    later = NOON + 3 * MINUTE
    assert timetable.following(later, RHYTHM, DAILY) == NOON + INTERVAL


def test_clock_set_forward(timetable: Timetable) -> None:
    # the start without the internet: the old time, then the right one
    timetable.changed = NOON
    assert timetable.following(NOON + MINUTE, RHYTHM, DAILY) == NOON + INTERVAL

    synchronized = NOON + 3 * HOUR
    following = timetable.following(synchronized, RHYTHM, DAILY)
    assert following is not None
    assert following < synchronized  # due


def test_one_photo_a_day(timetable: Timetable) -> None:
    morning = AtTimes(parse_times("9:00"), DAILY)

    assert timetable.following(NOON, morning, DAILY) == NOON  # the first one: now
    timetable.changed = NOON
    assert timetable.following(NOON, morning, DAILY) == NOON + 21 * HOUR
    # the frame was off at 9:00: the photo changes when it is on again
    late = timetable.following(NOON + 23 * HOUR, morning, DAILY)
    assert late == NOON + 21 * HOUR
    # but not when the working hours start the day after
    night = NOON + 34 * HOUR
    assert timetable.following(night, morning, DAILY) == NOON + 45 * HOUR


def test_failed_change_at_a_time_is_tried_again(timetable: Timetable) -> None:
    timetable.changed = NOON - 4 * HOUR

    at_ten = AtTimes(parse_times("10:00"), DAILY)
    timetable.wait(NOON - 2 * HOUR, INTERVAL)

    following = timetable.following(NOON - 2 * HOUR, at_ten, DAILY)
    assert following == NOON - 2 * HOUR + INTERVAL


def test_no_time_within_the_working_hours(timetable: Timetable) -> None:
    timetable.changed = NOON

    assert timetable.following(NOON, AtTimes(parse_times("5:00"), DAILY), DAILY) is None
