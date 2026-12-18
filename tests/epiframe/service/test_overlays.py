import logging
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from epiframe.plugins.problems import ProblemStore
from epiframe.plugins.schedule import Schedule
from epiframe.service.frame import Frame, Request, Trigger
from epiframe.service.overlays import CHECK, OverlayRefresh
from tests.epiframe.service.conftest import MakeFrame
from tests.epiframe.update.conftest import make_plugin

NOW = datetime(2026, 12, 15, 12).astimezone()  # within the working hours 8-20
HOURLY = Schedule(every=timedelta(hours=1))


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


def shown(minutes_ago: float, *, clean: bool = True) -> None:
    """The photo on the display, made ``minutes_ago`` before NOW."""
    made = (NOW - timedelta(minutes=minutes_ago)).timestamp()
    for name, wanted in (("photo.bmp", True), ("clean_photo.bmp", clean)):
        if wanted:
            Path(name).write_bytes(b"BM")
            os.utime(name, (made, made))


def plugin_of(frame: Frame, name: str = "Clock", **hooks: object) -> MagicMock:
    plugin = make_plugin(name, **({"schedule": HOURLY, "refresh": True} | hooks))
    plugin.folder = name.lower()
    frame.plugins.with_hook.side_effect = lambda hook: (  # type: ignore[attr-defined]
        [plugin] if hook == "refresh" else []
    )
    return plugin


def asked(triggers: list[Request]) -> int:
    return triggers.count(Trigger.OVERLAYS)


@pytest.fixture
def frame(make_frame: MakeFrame) -> Frame:
    return make_frame()


def test_refreshed_at_the_start_then_by_the_schedule(
    frame: Frame, triggers: list[Request], caplog: pytest.LogCaptureFixture
) -> None:
    plugin = plugin_of(frame)
    shown(60)
    refresh = OverlayRefresh(frame, threading.Event())

    refresh.step(NOW)
    refresh.step(NOW + timedelta(minutes=59))

    assert plugin.refresh.call_count == 1
    plugin.refresh.assert_called_with(frame)
    assert asked(triggers) == 1
    assert "Plugin Clock: the picture changed" in caplog.messages
    shown(-1)  # the overlays were put on

    refresh.step(NOW + timedelta(minutes=60))

    assert plugin.refresh.call_count == 2
    assert asked(triggers) == 2


def test_an_unchanged_picture_asks_for_nothing(
    frame: Frame, triggers: list[Request]
) -> None:
    plugin_of(frame, refresh=False)
    shown(60)

    OverlayRefresh(frame, threading.Event()).step(NOW)

    assert asked(triggers) == 0


def test_epaper_waits_for_the_overlay_interval(
    make_frame: MakeFrame, triggers: list[Request]
) -> None:
    frame = make_frame(overlay_interval="20")
    plugin_of(frame)
    shown(5)
    refresh = OverlayRefresh(frame, threading.Event())

    refresh.step(NOW)
    refresh.step(NOW + timedelta(minutes=14))
    assert asked(triggers) == 0

    refresh.step(NOW + timedelta(minutes=15))
    assert asked(triggers) == 1


def test_a_photo_change_coming_soon_shows_them(
    frame: Frame, triggers: list[Request]
) -> None:
    plugin_of(frame)
    shown(60)
    frame.next_update = NOW + timedelta(minutes=2)
    refresh = OverlayRefresh(frame, threading.Event())

    refresh.step(NOW)
    assert asked(triggers) == 0

    shown(-3)  # the photo changed
    frame.next_update = NOW + timedelta(minutes=21)
    refresh.step(NOW + timedelta(minutes=3))
    refresh.step(NOW + timedelta(minutes=40))
    assert asked(triggers) == 0  # nothing waits any more


def test_a_photo_change_sooner_than_the_interval(
    frame: Frame, triggers: list[Request]
) -> None:
    plugin_of(frame)
    shown(60)
    frame.next_update = NOW + timedelta(minutes=10)  # overlay_interval: 15

    OverlayRefresh(frame, threading.Event()).step(NOW)

    assert asked(triggers) == 1  # the overlays don't wait for it


def test_hdmi_waits_for_the_interval_too(
    make_frame: MakeFrame, triggers: list[Request]
) -> None:
    frame = make_frame(display_type="HDMI", overlay_interval="5")
    plugin_of(frame)
    shown(4)
    refresh = OverlayRefresh(frame, threading.Event())

    refresh.step(NOW)
    assert asked(triggers) == 0

    refresh.step(NOW + timedelta(minutes=1))
    assert asked(triggers) == 1


@pytest.mark.parametrize("display", ["SPI", "HDMI"])
def test_off_waits_for_the_photo_changes(
    make_frame: MakeFrame, triggers: list[Request], display: str
) -> None:
    frame = make_frame(overlay_interval="0", display_type=display)
    plugin = plugin_of(frame)
    shown(60)

    OverlayRefresh(frame, threading.Event()).step(NOW)

    plugin.refresh.assert_called_once()  # its data is ready for the next photo
    assert asked(triggers) == 0


@pytest.mark.parametrize("why", ["off hours", "busy"])
def test_waits_for_the_working_hours_and_the_photo_change(
    frame: Frame, triggers: list[Request], why: str
) -> None:
    plugin_of(frame)
    shown(60)
    refresh = OverlayRefresh(frame, threading.Event())

    if why == "off hours":
        refresh.step(NOW.replace(hour=22))
    else:
        with frame.changing():
            refresh.step(NOW)
    assert asked(triggers) == 0

    refresh.step(NOW + timedelta(minutes=1))
    assert asked(triggers) == 1


def test_nothing_to_put_them_on(frame: Frame, triggers: list[Request]) -> None:
    plugin_of(frame)
    shown(60, clean=False)  # a calibration pattern
    refresh = OverlayRefresh(frame, threading.Event())

    refresh.step(NOW)
    shown(60)
    refresh.step(NOW + timedelta(minutes=1))

    assert asked(triggers) == 0  # the change was dropped


def test_no_schedule_no_refresh(frame: Frame, triggers: list[Request]) -> None:
    plugin = plugin_of(frame, schedule=None)
    shown(60)
    refresh = OverlayRefresh(frame, threading.Event())

    refresh.step(NOW)
    refresh.step(NOW + timedelta(days=1))

    plugin.refresh.assert_not_called()
    assert asked(triggers) == 0


@pytest.mark.parametrize(
    ("schedule", "message"),
    [
        (Schedule(), "needs 'every' or 'at'"),
        (Schedule(at=("sunset",)), "latitude and the longitude"),
    ],
)
def test_a_wrong_schedule_is_logged_once(
    frame: Frame, caplog: pytest.LogCaptureFixture, schedule: Schedule, message: str
) -> None:
    plugin = plugin_of(frame, schedule=schedule)
    refresh = OverlayRefresh(frame, threading.Event())

    refresh.step(NOW)
    refresh.step(NOW + timedelta(days=1))

    plugin.refresh.assert_not_called()
    errors = [text for text in caplog.messages if "has a wrong schedule" in text]
    assert len(errors) == 1
    assert message in errors[0]


def test_the_sun_at_the_frame(make_frame: MakeFrame) -> None:
    frame = make_frame(lat="52.23", lon="21.01")
    plugin = plugin_of(frame, schedule=Schedule(at=("sunset",)))
    refresh = OverlayRefresh(frame, threading.Event())

    refresh.step(NOW)
    refresh.step(NOW + timedelta(days=1, minutes=1))  # past one sunset

    assert plugin.refresh.call_count == 2


def test_a_failed_refresh_is_logged(
    frame: Frame, triggers: list[Request], caplog: pytest.LogCaptureFixture
) -> None:
    def broken(frame: Frame) -> bool:
        raise OSError("no network")

    plugin_of(frame, refresh=broken)
    shown(60)

    OverlayRefresh(frame, threading.Event()).step(NOW)

    assert "Refresh of plugin Clock failed: OSError('no network')" in caplog.messages
    assert asked(triggers) == 0
    state = ProblemStore().problems()["clock"]
    assert (state.problem, state.by_core) == (
        "Refresh failed: OSError('no network')",
        True,
    )


def test_a_working_refresh_ends_its_problem(frame: Frame) -> None:
    plugin = plugin_of(frame)
    ProblemStore().report(plugin, "Refresh failed: x", by_core=True)

    OverlayRefresh(frame, threading.Event()).step(NOW)

    assert ProblemStore().problems() == {}


def test_weather_refresh(make_frame: MakeFrame, triggers: list[Request]) -> None:
    frame = make_frame(show_weather="1", weather_refresh="30")
    shown(10)
    refresh = OverlayRefresh(frame, threading.Event())

    refresh.step(NOW)
    assert asked(triggers) == 0

    refresh.step(NOW + timedelta(minutes=20))
    refresh.step(NOW + timedelta(minutes=21))  # the photo isn't made yet
    assert asked(triggers) == 1


@pytest.mark.parametrize("entries", [{"show_weather": "1"}, {"weather_refresh": "30"}])
def test_no_weather_refresh(
    make_frame: MakeFrame, triggers: list[Request], entries: dict[str, str]
) -> None:
    frame = make_frame(**entries)
    shown(600)

    OverlayRefresh(frame, threading.Event()).step(NOW)

    assert asked(triggers) == 0


def test_run_until_stopped(
    frame: Frame, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stopping = MagicMock(spec=threading.Event)
    stopping.is_set.side_effect = [False, False, True]
    refresh = OverlayRefresh(frame, stopping)
    monkeypatch.setattr(
        frame, "refresh", MagicMock(side_effect=[None, ValueError("x")])
    )

    refresh.run()

    stopping.wait.assert_called_with(CHECK)
    assert stopping.wait.call_count == 2
    assert "Error refreshing the overlays: x" in caplog.messages


def test_a_waiting_change_keeps_its_time(
    make_frame: MakeFrame, triggers: list[Request]
) -> None:
    frame = make_frame(show_weather="1", weather_refresh="1", overlay_interval="20")
    shown(5)
    refresh = OverlayRefresh(frame, threading.Event())

    refresh.step(NOW)
    refresh.step(NOW + timedelta(minutes=1))  # due again, still waiting
    shown(-2)  # a photo change after the first change: it shows it
    refresh.step(NOW + timedelta(minutes=3))

    assert asked(triggers) == 0
