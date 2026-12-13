from datetime import datetime

import pytest

from epiframe.config.changes import UNSAVED
from epiframe.service.commands import InvalidArgument, Refused
from epiframe.service.frame import Frame
from epiframe.service.setting_commands import (
    ALL_PHOTOS,
    FILTER_USAGE,
    INTERVAL_USAGE,
    NEXT_PHOTO,
    NO_SLEEP,
    SLEEP_SAME,
    SLEEP_USAGE,
    WEATHER_USAGE,
    WITHIN_A_MINUTE,
)
from epiframe.web.extensions import Level
from tests.epiframe.service.conftest import MakeFrame

WEATHER_READY = {"apikey": "key", "lat": "53.2", "lon": "7.7"}
WEEK = 7


def run(frame: Frame, text: str) -> str:
    name, _, argument = text.partition(" ")
    command = frame.commands.get(name)
    assert command is not None
    return command.run(argument)


def week(value: str) -> str:
    return ",".join([value] * WEEK)


def test_commands(frame: Frame) -> None:
    found = [frame.commands.get(n) for n in ("weather", "filter", "interval", "sleep")]

    for command in found:
        assert command is not None
        assert (command.level, command.api, command.bot) == (Level.ADMIN, False, True)
        assert command.argument is not None
        # the help of the bot is sent as Markdown
        assert not set("*_`[") & set(command.description)


# ---------------------------------------------------------------------- weather


def test_weather(make_frame: MakeFrame) -> None:
    frame = make_frame(**WEATHER_READY)
    assert run(frame, "weather") == "Weather: off"

    assert run(frame, "weather ON") == f"OK\nWeather: on\n{NEXT_PHOTO}"
    assert frame.config.get("show_weather") == "1"
    assert run(frame, "weather") == "Weather: on"
    assert run(frame, "weather off") == f"OK\nWeather: off\n{NEXT_PHOTO}"


def test_weather_without_the_key(frame: Frame) -> None:
    with pytest.raises(InvalidArgument) as raised:
        run(frame, "weather on")

    assert "apikey configuration entry is missing!" in raised.value.message
    assert frame.config.get("show_weather") == "0"


def test_warning_is_answered(make_frame: MakeFrame) -> None:
    frame = make_frame(**WEATHER_READY, busy_icon="1", icons_position="1", position="1")

    answer = run(frame, "weather on")

    assert "the status icons are in the same corner as the weather stamp" in answer
    assert frame.config.get("show_weather") == "1"


def test_unsaved_settings(frame: Frame) -> None:
    frame.config.set("contrast", "33")

    with pytest.raises(Refused) as raised:
        run(frame, "weather off")

    assert raised.value.message == UNSAVED


# ----------------------------------------------------------------------- filter


@pytest.mark.parametrize(
    ("argument", "start", "end", "text"),
    [
        (
            "2019-01-01 2019-12-31",
            "2019-01-01 00:00:00",
            "2019-12-31 23:59:59",
            "Photos from 2019-01-01 to 2019-12-31",
        ),
        ("2019-06-01", "2019-06-01 00:00:00", "", "Photos from 2019-06-01"),
        ("off", "", "", ALL_PHOTOS),
    ],
)
def test_filter(
    make_frame: MakeFrame, argument: str, start: str, end: str, text: str
) -> None:
    frame = make_frame(photos_to="2018-01-01 12:00:00")
    assert run(frame, "filter") == "Photos to 2018-01-01 12:00:00"

    assert run(frame, f"filter {argument}") == f"OK\n{text}\n{NEXT_PHOTO}"

    assert frame.config.get("photos_from") == start
    assert frame.config.get("photos_to") == end


# --------------------------------------------------------------------- interval


@pytest.mark.parametrize(
    ("argument", "seconds", "text"),
    [
        ("30m", 1800, "30 min"),
        ("30 min", 1800, "30 min"),
        ("2H", 7200, "2 h"),
        ("1h30m", 5400, "1 h 30 min"),
        ("1h 30m 5s", 5405, "1 h 30 min 5 s"),
        ("200s", 200, "3 min 20 s"),
    ],
)
def test_interval(frame: Frame, argument: str, seconds: int, text: str) -> None:
    answer = run(frame, f"interval {argument}")

    assert answer == f"OK\nInterval: {text}\n{WITHIN_A_MINUTE}"
    assert frame.slide_interval == seconds
    assert run(frame, "interval") == f"Interval: {text}"


# ------------------------------------------------------------------------ times


def test_times(frame: Frame) -> None:
    assert run(frame, "times") == "No fixed times: the photo changes every 10 min"

    for argument in ("7:00 *:30", "7:00, *:30", "7:00,*:30"):
        answer = run(frame, f"times {argument}")
        assert answer == f"OK\nThe photo changes at 7:00, *:30\n{WITHIN_A_MINUTE}"
        assert frame.config.get("change_times") == "7:00,*:30"
    assert run(frame, "interval").splitlines()[1].startswith("Not used now")

    run(frame, "times off")
    assert frame.config.get("change_times") == ""


# ------------------------------------------------------------------------ sleep


@pytest.mark.parametrize(
    ("argument", "start", "stop"),
    [
        ("23 6", "06:00", "23:00"),
        ("22:30 6:15", "06:15", "22:30"),
        ("0 6", "06:00", "00:00"),
        ("24 6", "06:00", "00:00"),
        ("1 7", "07:00", "01:00"),
        ("22 24", "00:00", "22:00"),
    ],
)
def test_sleep(frame: Frame, argument: str, start: str, stop: str) -> None:
    answer = run(frame, f"sleep {argument}")

    hours = f"Working hours, every day: from {start} to {stop}"
    assert answer == f"OK\n{hours}\n{WITHIN_A_MINUTE}"
    assert frame.config.get("start_times") == week(start)
    assert frame.config.get("stop_times") == week(stop)


def test_sleep_off(frame: Frame) -> None:
    assert run(frame, "sleep off") == f"OK\n{NO_SLEEP}\n{WITHIN_A_MINUTE}"

    for day in range(1, WEEK + 1):
        for hour in (0, 3, 12, 23):
            assert frame.working(datetime(2026, 12, day, hour, 0).astimezone())


def test_show_different_days(make_frame: MakeFrame) -> None:
    frame = make_frame(
        start_times="6:00,6:00,6:00,6:00,6:00,8:00,-",
        stop_times="22:00,22:00,22:00,22:00,-,23:00,-",
    )

    assert run(frame, "sleep").splitlines() == [
        "Working hours:",
        "Mon: from 6:00 to 22:00",
        "Tue: from 6:00 to 22:00",
        "Wed: from 6:00 to 22:00",
        "Thu: from 6:00 to 22:00",
        "Fri: from 6:00, no stop",
        "Sat: from 8:00 to 23:00",
        "Sun: no start",
    ]


# -------------------------------------------------------------- wrong arguments


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("weather maybe", WEATHER_USAGE),
        ("filter 2019", FILTER_USAGE),
        ("filter 2019-13-01", FILTER_USAGE),
        ("filter 2019-01-01 2019-12-31 2020-01-01", FILTER_USAGE),
        (
            "filter 2020-01-01 2019-01-01",
            "photos_from configuration entry error: Configuration photos_from time is"
            " older than photos_to!",
        ),
        ("interval 30", INTERVAL_USAGE),
        ("interval often", INTERVAL_USAGE),
        ("interval 9999999h", INTERVAL_USAGE),
        ("interval 1m", "slide_interval configuration entry should be >= 180!"),
        ("sleep 23", SLEEP_USAGE),
        ("sleep 23 6 7", SLEEP_USAGE),
        ("sleep late early", SLEEP_USAGE),
        ("sleep 25 6", SLEEP_USAGE),
        ("sleep 23 6:75", SLEEP_USAGE),
        (
            "times 7:00 7:01",
            "change_times configuration entry error: There must be at least 3 minutes"
            " between two changes!",
        ),
        ("sleep 7 7:00", SLEEP_SAME),
    ],
)
def test_wrong_arguments(frame: Frame, text: str, message: str) -> None:
    before = frame.config_file.read_text()

    with pytest.raises(InvalidArgument) as raised:
        run(frame, text)

    assert message in raised.value.message
    assert frame.config_file.read_text() == before
