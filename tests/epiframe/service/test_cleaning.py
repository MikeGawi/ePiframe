from datetime import datetime

import pytest

from epiframe.config import paths
from epiframe.display.controller import DisplayState, StateFile
from epiframe.service.cleaning import NightlyCleaning
from epiframe.service.frame import Care, Trigger
from tests.epiframe.service.conftest import MakeFrame

ON = {"nightly_cleaning": "1", "nightly_cleaning_time": "03:00"}


def at(clock: str, day: int = 11) -> datetime:
    return datetime.strptime(f"2026-12-{day} {clock}", "%Y-%m-%d %H:%M")


def test_once_a_day(make_frame: MakeFrame, triggers: list[Trigger | Care]) -> None:
    cleaning = NightlyCleaning(make_frame(**ON))

    for moment in (at("02:59"), at("03:00"), at("03:01"), at("12:00")):
        cleaning.check(moment)
    assert triggers == [Care.CLEAN]

    cleaning.check(at("03:00", day=12))
    assert triggers == [Care.CLEAN, Care.CLEAN]


@pytest.mark.parametrize(
    ("clock", "asked"), [("03:59", True), ("04:00", False), ("14:00", False)]
)
def test_not_long_after_its_time(
    clock: str, asked: bool, make_frame: MakeFrame, triggers: list[Trigger | Care]
) -> None:
    # the frame was turned on later, or its clock was wrong until now
    NightlyCleaning(make_frame(**ON)).check(at(clock))

    assert bool(triggers) is asked


@pytest.mark.parametrize(("cleaned", "asked"), [("02:30", True), ("03:01", False)])
def test_cleaned_before_a_restart_of_the_service(
    cleaned: str, asked: bool, make_frame: MakeFrame, triggers: list[Trigger | Care]
) -> None:
    state = DisplayState(cleaned=int(at(cleaned).timestamp()))
    StateFile(paths.DISPLAY_STATE_FILE).save(state)

    NightlyCleaning(make_frame(**ON)).check(at("03:05"))

    assert bool(triggers) is asked


@pytest.mark.parametrize("entries", [{}, ON | {"display_type": "HDMI"}])
def test_off(
    entries: dict[str, str], make_frame: MakeFrame, triggers: list[Trigger | Care]
) -> None:
    NightlyCleaning(make_frame(**entries)).check(at("03:00"))

    assert triggers == []


def test_now_is_the_default(make_frame: MakeFrame) -> None:
    now = f"{datetime.now():%H:%M}"
    cleaning = NightlyCleaning(make_frame(**ON | {"nightly_cleaning_time": now}))

    cleaning.check()

    assert cleaning._asked is not None
