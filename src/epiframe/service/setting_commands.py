"""The commands that change the few settings changed often: the weather stamp,
the dates of the photos, the interval or the times of the photo changes and the
working hours.

They are bot commands only: the REST API has ``/api/settings``. Without an
argument a command shows the setting. The change goes through
``Frame.change_settings``: the same checks as in the WebUI and the REST API.
"""

import re
from collections.abc import Callable, Mapping
from datetime import date, time
from functools import partial
from typing import Protocol

from epiframe.config.changes import Change, ChangeError, UnsavedSettings
from epiframe.config.property import Choice, ValueSource
from epiframe.core.schedule import DAYS, DELIMITER, NO_TIME, TIME_FORMAT
from epiframe.service.commands import (
    OFF,
    OK,
    ON,
    Argument,
    Command,
    InvalidArgument,
    Refused,
)
from epiframe.web.extensions import Level

NEXT_PHOTO = "Used from the next photo change (/next: now)"
WITHIN_A_MINUTE = "Used within a minute"
# the settings of the photo scheduler: it looks at them every minute
SCHEDULE = {"slide_interval", "change_times", "start_times", "stop_times"}
WEATHER = "Weather: {}"
WEATHER_USAGE = "Use /weather on or /weather off"
ALL_PHOTOS = "Photos of all dates"
FILTER = "Photos{}{}"
FILTER_USAGE = (
    "Use /filter 2019-01-01 2019-12-31 (from, to), /filter 2019-01-01 (from) or"
    " /filter off"
)
INTERVAL = "Interval: {}"
INTERVAL_USAGE = "Use e.g. /interval 30m, /interval 2h or /interval 1h30m"
INTERVAL_NOT_USED = "Not used now: the photo changes at {} (/times off: use it)"
TIMES = "The photo changes at {}"
NO_TIMES = "No fixed times: the photo changes every {}"
SLEEP_USAGE = (
    "Use e.g. /sleep 23 6 (sleep from 23:00 to 6:00, every day), /sleep 22:30 6:15 or"
    " /sleep off"
)
SLEEP_SAME = "The sleep must start and end at different times"
NO_SLEEP = "Working all the time"
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

DAY_START, DAY_END = " 00:00:00", " 23:59:59"  # of photos_from and photos_to
FILTER_DATES = 2  # from and to
MIDNIGHT = time(0)
# limited digits: the waiting time of a thread has a limit on a 32-bit system
DURATION = re.compile(r"(?:(\d{1,3})h)?(?:(\d{1,5})m(?:in)?)?(?:(\d{1,6})s)?")
CLOCK = re.compile(r"(\d{1,2})(?::(\d{2}))?")
HOURS_A_DAY = 24


class Frame(Protocol):
    """What the commands need (:class:`epiframe.service.frame.Frame`)."""

    def saved_config(self) -> ValueSource: ...

    def change_settings(self, values: Mapping[str, Choice]) -> Change: ...


Values = dict[str, Choice]
Parse = Callable[[str], Values]  # InvalidArgument when the argument is wrong
Show = Callable[[ValueSource], str]


def _run(frame: Frame, parse: Parse, show: Show, argument: str) -> str:
    """Show the setting, or change it and show the new value."""
    if not argument.strip():
        return show(frame.saved_config())
    values = parse(argument.strip().lower())
    try:
        done = frame.change_settings(values)
    except UnsavedSettings as error:
        raise Refused(str(error)) from error
    except ChangeError as error:
        raise InvalidArgument(str(error)) from error
    state = show(frame.saved_config())
    used = WITHIN_A_MINUTE if values.keys() <= SCHEDULE else NEXT_PHOTO
    return "\n".join([OK, state, *done.warnings.values(), used])


# ---------------------------------------------------------------------- weather


def parse_weather(argument: str) -> Values:
    if argument not in ON | OFF:
        raise InvalidArgument(WEATHER_USAGE)
    return {"show_weather": argument in ON}


def show_weather(config: ValueSource) -> str:
    return WEATHER.format("on" if config.getint("show_weather") else "off")


# ----------------------------------------------------------------------- filter


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise InvalidArgument(FILTER_USAGE) from None


def parse_filter(argument: str) -> Values:
    if argument in OFF:
        return {"photos_from": "", "photos_to": ""}
    days = [_date(word) for word in argument.split()]
    if len(days) > FILTER_DATES:
        raise InvalidArgument(FILTER_USAGE)
    end = f"{days[1]}{DAY_END}" if len(days) == FILTER_DATES else ""
    return {"photos_from": f"{days[0]}{DAY_START}", "photos_to": end}


def show_filter(config: ValueSource) -> str:
    start = config.get("photos_from").removesuffix(DAY_START)
    end = config.get("photos_to").removesuffix(DAY_END)
    if not start and not end:
        return ALL_PHOTOS
    return FILTER.format(f" from {start}" if start else "", f" to {end}" if end else "")


# --------------------------------------------------------------------- interval


def parse_interval(argument: str) -> Values:
    found = DURATION.fullmatch("".join(argument.split()))
    if found is None:
        raise InvalidArgument(INTERVAL_USAGE)
    hours, minutes, seconds = (int(number or 0) for number in found.groups())
    return {"slide_interval": hours * 3600 + minutes * 60 + seconds}


def duration_text(seconds: int) -> str:
    """``1 h 30 min`` (seconds only when there are any)."""
    minutes, rest = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    units = ((hours, "h"), (minutes, "min"), (rest, "s"))
    return " ".join(f"{number} {unit}" for number, unit in units if number)


def show_interval(config: ValueSource) -> str:
    interval = INTERVAL.format(duration_text(config.getint("slide_interval")))
    times = config.get("change_times")
    return f"{interval}\n{INTERVAL_NOT_USED.format(times)}" if times else interval


# ------------------------------------------------------------------------ times


def parse_change_times(argument: str) -> Values:
    if argument in OFF:
        return {"change_times": ""}
    return {"change_times": DELIMITER.join(argument.replace(DELIMITER, " ").split())}


def show_change_times(config: ValueSource) -> str:
    times = config.get("change_times")
    if times:
        return TIMES.format(", ".join(times.split(DELIMITER)))
    interval = duration_text(config.getint("slide_interval"))
    return NO_TIMES.format(interval)


# ------------------------------------------------------------------------ sleep


def _clock(text: str) -> time:
    """``23``, ``22:30`` or ``24`` (midnight)."""
    found = CLOCK.fullmatch(text)
    if found is None:
        raise InvalidArgument(SLEEP_USAGE)
    hours, minutes = int(found[1]), int(found[2] or 0)
    if (hours, minutes) == (HOURS_A_DAY, 0):
        return MIDNIGHT
    try:
        return time(hours, minutes)
    except ValueError:
        raise InvalidArgument(SLEEP_USAGE) from None


def _every_day(value: str) -> str:
    return DELIMITER.join([value] * DAYS)


def parse_sleep(argument: str) -> Values:
    """The stop and the start time of every day."""
    if argument in OFF:
        start, stop = MIDNIGHT.strftime(TIME_FORMAT), NO_TIME
        return {"start_times": _every_day(start), "stop_times": _every_day(stop)}
    try:
        stop_text, start_text = argument.split()
    except ValueError:
        raise InvalidArgument(SLEEP_USAGE) from None
    sleep, wake = _clock(stop_text), _clock(start_text)
    if sleep == wake:
        raise InvalidArgument(SLEEP_SAME)
    return {
        "start_times": _every_day(wake.strftime(TIME_FORMAT)),
        "stop_times": _every_day(sleep.strftime(TIME_FORMAT)),
    }


def _hours(start: str, stop: str) -> str:
    if start == NO_TIME:
        return "no start"
    return f"from {start}" + (f" to {stop}" if stop != NO_TIME else ", no stop")


ALWAYS = tuple(_hours(start, NO_TIME) for start in ("0:00", "00:00"))


def _week(config: ValueSource, name: str) -> list[str]:
    return [value.strip() for value in config.get(name).split(DELIMITER)]


def show_sleep(config: ValueSource) -> str:
    starts, stops = _week(config, "start_times"), _week(config, "stop_times")
    days = list(map(_hours, starts, stops))
    if len(set(days)) > 1:
        lines = map("{}: {}".format, DAY_NAMES, days)
        return "\n".join(["Working hours:", *lines])
    if days[0] in ALWAYS:
        return NO_SLEEP
    return f"Working hours, every day: {days[0]}"


# ---------------------------------------------------------------------- commands


def setting_commands(frame: Frame) -> list[Command]:
    def command(
        name: str, description: str, argument: Argument, parse: Parse, show: Show
    ) -> Command:
        return Command(
            name,
            description,
            Level.ADMIN,  # as the settings in the WebUI and the REST API
            partial(_run, frame, parse, show),
            argument=argument,
            api=False,  # the REST API has /api/settings
        )

    return [
        command(
            "weather",
            "Show or change the weather stamp (# = on/off)",
            Argument("weather", "On or off?"),
            parse_weather,
            show_weather,
        ),
        command(
            "filter",
            "Show or change the dates of the photos (# = from to, or off)",
            Argument("dates", "From when to when?"),
            parse_filter,
            show_filter,
        ),
        command(
            "interval",
            "Show or change the time between photos (# = 30m, 2h)",
            Argument("time", "How long is each photo shown?"),
            parse_interval,
            show_interval,
        ),
        command(
            "times",
            "Show or change the times of the photo changes (# = 7:00 19:00, or off)",
            Argument("times", "At what times? E.g. 7:00 19:00, or *:00 (every hour)"),
            parse_change_times,
            show_change_times,
        ),
        command(
            "sleep",
            "Show or change the sleep hours (# = 23 6, or off)",
            Argument("hours", "From when to when?"),
            parse_sleep,
            show_sleep,
        ),
    ]
