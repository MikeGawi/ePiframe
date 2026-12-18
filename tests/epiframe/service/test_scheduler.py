import logging
import threading
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from epiframe.config import paths
from epiframe.service import scheduler as scheduler_module
from epiframe.service.frame import Care, Frame, Trigger, Wake, timestamp_text
from epiframe.service.hold import FOREVER
from epiframe.service.published import read_published
from epiframe.service.scheduler import (
    CHECK,
    NO_NEXT,
    ON_HOLD,
    OVERLAYS,
    RESUMED,
    SLEEP_NOTICE_EVERY,
    SLEEPING,
    STARTING,
    TEMPORARY,
    TEMPORARY_ENDED,
    TEMPORARY_OFF_HOURS,
    TRIGGERED,
    PhotoScheduler,
)
from epiframe.temporary.model import Content, Kind
from tests.epiframe.service.conftest import MakeFrame

HDMI = {"display_type": "HDMI", "control_display_power": "1"}


class Starts(list[tuple[str, ...]]):
    """Records the ``start_refresh`` calls; :attr:`event` is set on each."""

    def __init__(self) -> None:
        super().__init__()
        self.event = threading.Event()
        self.shown = True

    def __call__(self, arguments: Sequence[str]) -> bool:
        self.append(tuple(arguments))
        self.event.set()
        return self.shown


@pytest.fixture
def starts() -> Starts:
    return Starts()


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


MakeScheduler = Callable[..., PhotoScheduler]


@pytest.fixture
def cares() -> MagicMock:
    """``take_care``: the power stays on."""
    return MagicMock(return_value=False)


@pytest.fixture
def make_scheduler(
    make_frame: MakeFrame, starts: Starts, cares: MagicMock
) -> MakeScheduler:
    def make(
        *, working: bool = True, scheduled: bool = True, **entries: str
    ) -> PhotoScheduler:
        frame = make_frame(**(HDMI | entries))
        frame.working = lambda now=None: working  # type: ignore[method-assign]
        return PhotoScheduler(frame, starts, cares, scheduled=scheduled)

    return make


def hdmi(frame: Frame) -> MagicMock:
    power: MagicMock = frame.hdmi  # type: ignore[assignment]
    return power


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records]


# they use the real clock: work all the time, whenever the tests run
ALWAYS = {"start_times": ",".join(["0:00"] * 7), "stop_times": ",".join(["-"] * 7)}


def test_task_changes_the_photo(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(slide_interval="300", **ALWAYS)

    scheduler.task()

    assert starts == [("prepare",)]
    hdmi(scheduler.frame).set.assert_called_once_with(True)
    assert STARTING in messages(caplog)
    changed = scheduler.frame.timetable.changed
    assert changed is not None
    assert scheduler.frame.next_update == changed + timedelta(minutes=5)
    assert messages(caplog)[-1].endswith(timestamp_text(scheduler.frame.next_update))

    scheduler.task()  # not due yet

    assert starts == [("prepare",)]
    scheduler.task(now=changed + timedelta(minutes=5))
    assert starts == [("prepare",)] * 2


def test_task_publishes_the_next_change(make_scheduler: MakeScheduler) -> None:
    Path(paths.STATUS_FILE).parent.mkdir()  # the runtime folder of the service
    scheduler = make_scheduler()

    scheduler.task()

    published = read_published()
    assert published is not None
    assert published.next_update is not None
    assert scheduler.frame.next_update is not None
    assert published.next_update.timestamp() == pytest.approx(
        scheduler.frame.next_update.timestamp()
    )


def test_failed_change_is_tried_after_an_interval(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler(slide_interval="300", interval_mult="1", **ALWAYS)
    long_ago = datetime.now().astimezone() - timedelta(hours=2)
    scheduler.frame.timetable.changed = long_ago
    scheduler.frame.multiplier.save(2)
    starts.shown = False

    scheduler.task()

    assert scheduler.frame.timetable.changed == long_ago  # a restart tries at once
    assert scheduler.frame.multiplier.read() == 0
    pause = scheduler.pause()
    assert pause == CHECK
    assert scheduler.frame.next_update is not None
    wait = scheduler.frame.next_update - datetime.now().astimezone()
    assert timedelta(minutes=4) < wait <= timedelta(minutes=5)


# ----------------------------------------------------------- start of the service

NOW = datetime(2026, 12, 9, 12).astimezone()


def photo_of_the_last_run(scheduler: PhotoScheduler, changed: datetime) -> None:
    scheduler.frame.path("photo_convert_filename").write_bytes(b"BM")
    scheduler.frame.timetable.photo_changed(changed)


def test_first_start_changes_the_photo_soon(make_scheduler: MakeScheduler) -> None:
    Path(paths.STATUS_FILE).parent.mkdir()
    scheduler = make_scheduler()

    scheduler.begin(NOW)

    # epiframe status knows the service runs while the first change runs
    expected = NOW + timedelta(seconds=10)
    assert scheduler.frame.next_update == expected
    assert scheduler.pause(NOW) == 10
    published = read_published()
    assert published is not None
    assert published.next_update == expected


def test_start_keeps_the_photo(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(slide_interval="600", display_type="SPI")
    photo_of_the_last_run(scheduler, NOW - timedelta(minutes=4))

    scheduler.begin(NOW)
    scheduler.task(now=NOW + timedelta(minutes=1))

    assert scheduler.frame.next_update == NOW + timedelta(minutes=6)
    assert starts == []
    assert RESUMED in messages(caplog)
    scheduler.task(now=NOW + timedelta(minutes=6))
    assert starts == [("prepare",)]


def test_start_with_an_overdue_photo(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler(slide_interval="600")
    photo_of_the_last_run(scheduler, NOW - timedelta(days=1))

    scheduler.begin(NOW)

    assert scheduler.frame.next_update == NOW + timedelta(seconds=10)


def test_hdmi_shows_the_photo_again_after_a_start(
    make_scheduler: MakeScheduler, starts: Starts, cares: MagicMock
) -> None:
    scheduler = make_scheduler()
    photo_of_the_last_run(scheduler, NOW)
    scheduler.begin(NOW)

    scheduler.task(now=NOW)
    scheduler.task(now=NOW)

    cares.assert_called_once_with(Care.SHOW)
    assert starts == []


def test_epaper_keeps_the_photo_after_a_start(
    make_scheduler: MakeScheduler, cares: MagicMock
) -> None:
    scheduler = make_scheduler(display_type="SPI")
    photo_of_the_last_run(scheduler, NOW)
    scheduler.begin(NOW)

    scheduler.task(now=NOW)

    cares.assert_not_called()


def test_start_without_the_schedule(make_scheduler: MakeScheduler) -> None:
    Path(paths.STATUS_FILE).parent.mkdir()
    scheduler = make_scheduler(scheduled=False)

    scheduler.begin()

    assert scheduler.frame.next_update is None
    assert scheduler.pause() is None
    published = read_published()
    assert published is not None
    assert published.next_update is None


def test_run_announces_the_first_change(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    Path(paths.STATUS_FILE).parent.mkdir()
    scheduler = make_scheduler()
    scheduler.stop()

    scheduler.run()

    published = read_published()
    assert published is not None
    assert published.next_update is not None
    assert starts == []


def test_pause(make_scheduler: MakeScheduler) -> None:
    scheduler = make_scheduler()

    for seconds, expected in ((600, CHECK), (5, 5), (-5, 0)):
        scheduler.frame.next_update = NOW + timedelta(seconds=seconds)
        assert scheduler.pause(NOW) == expected
    scheduler.frame.next_update = None  # never, until the settings change
    assert scheduler.pause(NOW) == CHECK


def test_trigger_arguments(make_scheduler: MakeScheduler, starts: Starts) -> None:
    scheduler = make_scheduler()

    scheduler.task(Trigger.REDISPLAY)

    assert starts == [("prepare", "--again")]


def test_overlays_keep_the_next_change(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(slide_interval="300")
    scheduler.frame.timetable.changed = NOW
    scheduler.task(now=NOW)
    following = scheduler.frame.next_update

    scheduler.task(Trigger.OVERLAYS, now=NOW + timedelta(minutes=1))

    assert starts == [("prepare", "--overlays")]
    assert scheduler.frame.timetable.changed == NOW
    assert scheduler.frame.next_update == following
    assert OVERLAYS in messages(caplog)
    assert STARTING not in messages(caplog)


def test_a_due_photo_puts_the_overlays_on_anyway(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler(slide_interval="300")
    scheduler.frame.timetable.changed = NOW

    scheduler.task(Trigger.OVERLAYS, now=NOW + timedelta(minutes=5))

    assert starts == [("prepare",)]


def test_no_overlays_in_the_off_hours(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler(working=False, allow_triggers="1")

    scheduler.task(Trigger.OVERLAYS)

    assert starts == []


@pytest.mark.parametrize(
    "order",
    [
        (Trigger.NEXT_PHOTO, Trigger.OVERLAYS),
        (Trigger.OVERLAYS, Trigger.NEXT_PHOTO),
    ],
)
def test_overlays_never_replace_a_photo_change(
    make_scheduler: MakeScheduler, order: tuple[Trigger, Trigger]
) -> None:
    scheduler = make_scheduler()

    for trigger in order:
        scheduler.trigger(trigger)

    assert scheduler.wait(0) == (False, Trigger.NEXT_PHOTO)


def test_overlays_are_no_activity(
    make_scheduler: MakeScheduler, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler()

    scheduler.trigger(Trigger.OVERLAYS)

    assert scheduler.wait(0) == (False, Trigger.OVERLAYS)
    assert TRIGGERED not in messages(caplog)


def test_off_hours(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(working=False)

    for _ in range(SLEEP_NOTICE_EVERY + 1):
        scheduler.task()

    assert starts == []
    hdmi(scheduler.frame).set.assert_called_with(False)
    assert messages(caplog).count(SLEEPING) == 2  # first and 11th check
    assert "Next update" not in caplog.text


def test_photo_asked_for_in_the_off_hours_stays_on(
    make_scheduler: MakeScheduler, monkeypatch: pytest.MonkeyPatch
) -> None:
    scheduler = make_scheduler(working=False, slide_interval="300")
    clock = MagicMock(return_value=1000.0)
    monkeypatch.setattr("epiframe.service.scheduler.time.monotonic", clock)
    power = hdmi(scheduler.frame).set
    scheduler.task(Trigger.NEXT_PHOTO)

    clock.return_value += 299
    scheduler.task()

    power.assert_called_once_with(True)
    clock.return_value += 1
    scheduler.task()
    power.assert_called_with(False)


def test_screen_goes_on_with_the_working_hours(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler(working=False)
    scheduler.frame.timetable.changed = datetime.now().astimezone()
    scheduler.task()
    scheduler.frame.working = lambda now=None: True  # type: ignore[method-assign]
    power = hdmi(scheduler.frame).set
    power.reset_mock()

    scheduler.task()
    scheduler.task()  # once: display off during the working hours stays off

    power.assert_called_once_with(True)
    assert starts == []


def test_sleep_notice_starts_again_after_work(
    make_scheduler: MakeScheduler, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(working=False, allow_triggers="1")
    scheduler.task()
    scheduler.task(Trigger.NEXT_PHOTO)
    scheduler._lit_until = 0

    scheduler.task()

    assert messages(caplog).count(SLEEPING) == 2


@pytest.mark.parametrize(("allowed", "expected"), [("1", [("prepare",)]), ("0", [])])
def test_trigger_off_hours(
    make_scheduler: MakeScheduler,
    starts: Starts,
    allowed: str,
    expected: list[tuple[str, ...]],
) -> None:
    scheduler = make_scheduler(working=False, allow_triggers=allowed)

    scheduler.task(Trigger.NEXT_PHOTO)

    assert starts == expected


def test_trigger_without_working_hours(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    never = ",".join(["-"] * 7)
    scheduler = make_scheduler(
        working=False, allow_triggers="1", start_times=never, stop_times=never
    )

    scheduler.task(Trigger.NEXT_PHOTO)

    assert starts == [("prepare",)]
    assert scheduler.frame.next_update is None
    assert messages(caplog)[-1] == NO_NEXT


def test_multiplier_keeps_the_photo(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler(interval_mult="1", slide_interval="300")
    scheduler.frame.timetable.changed = NOW
    scheduler.frame.multiplier.save(3)  # the photo stays 3 intervals

    for minutes in (5, 10, 14):
        scheduler.task(now=NOW + timedelta(minutes=minutes))

    assert starts == []
    scheduler.task(now=NOW + timedelta(minutes=15))
    assert starts == [("prepare",)]


def test_trigger_skips_the_multiplier(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler(interval_mult="1")
    scheduler.frame.multiplier.save(2)

    scheduler.task(Trigger.NEXT_PHOTO)

    assert starts == [("prepare",)]


def test_safe_task_logs_errors(
    make_scheduler: MakeScheduler, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler()
    scheduler.frame.refresh = MagicMock(side_effect=ValueError("broken"))  # type: ignore[method-assign]

    scheduler.safe_task()

    assert "Error changing the photo: broken" in caplog.text
    assert scheduler.pause() == CHECK


def test_wait_times_out(make_scheduler: MakeScheduler) -> None:
    assert make_scheduler().wait(0) == (False, None)


def test_trigger_wakes_the_wait(
    make_scheduler: MakeScheduler, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler()

    scheduler.trigger(Trigger.REDISPLAY)

    assert TRIGGERED in messages(caplog)
    assert scheduler.wait(None) == (False, Trigger.REDISPLAY)
    assert scheduler.wait(0) == (False, None)  # taken once


def run_in_thread(scheduler: PhotoScheduler) -> threading.Thread:
    thread = threading.Thread(target=scheduler.run)
    thread.start()
    return thread


def stop(scheduler: PhotoScheduler, thread: threading.Thread) -> None:
    scheduler.stop()
    thread.join(timeout=10)
    assert not thread.is_alive()


def test_run_starts_after_the_initial_delay(
    make_scheduler: MakeScheduler, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler_module, "INITIAL_DELAY", 0)
    scheduler = make_scheduler(**ALWAYS)

    thread = run_in_thread(scheduler)
    assert starts.event.wait(10)
    stop(scheduler, thread)

    assert starts == [("prepare",)]


def test_run_unscheduled_waits_for_triggers(
    make_scheduler: MakeScheduler, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler_module, "INITIAL_DELAY", 0)
    scheduler = make_scheduler(scheduled=False)

    thread = run_in_thread(scheduler)
    assert not starts.event.wait(0.2)
    scheduler.trigger(Trigger.NEXT_PHOTO)
    assert starts.event.wait(10)
    stop(scheduler, thread)

    assert starts == [("prepare",)]


def test_stop_before_run(make_scheduler: MakeScheduler, starts: Starts) -> None:
    scheduler = make_scheduler()
    scheduler.stop()

    scheduler.run()

    assert starts == []


def test_trigger_during_an_update_runs_after_it(make_frame: MakeFrame) -> None:
    frame = make_frame(**HDMI)
    frame.working = lambda now=None: False  # type: ignore[method-assign]
    running = threading.Event()
    finish = threading.Event()
    calls: list[tuple[str, ...]] = []

    def update(arguments: Sequence[str]) -> bool:
        calls.append(tuple(arguments))
        running.set()
        return finish.wait(10)  # the update runs (the scheduler waits for it)

    scheduler = PhotoScheduler(frame, update, MagicMock(), scheduled=False)
    thread = run_in_thread(scheduler)
    scheduler.trigger(Trigger.NEXT_PHOTO)
    assert running.wait(10)
    running.clear()
    scheduler.trigger(Trigger.REDISPLAY)  # queued, the running one goes on
    scheduler.trigger(Trigger.REDISPLAY)

    assert calls == [("prepare",)]
    finish.set()
    assert running.wait(10)
    stop(scheduler, thread)

    # the queued requests ran right after it, once
    assert calls == [("prepare",), ("prepare", "--again")]


# ------------------------------------------------------------ care for the panel


def test_care_wakes_the_scheduler_and_keeps_the_photo_time(
    make_scheduler: MakeScheduler, starts: Starts, cares: MagicMock
) -> None:
    scheduler = make_scheduler()
    scheduler.trigger(Care.CLEAN)

    assert scheduler.wait(None) == (False, None)
    scheduler.frame.next_update = NOW
    scheduler.turn(None)

    assert scheduler.frame.next_update == NOW

    cares.assert_called_once_with(Care.CLEAN)
    assert starts == []
    assert scheduler.care() is False  # taken once


def test_photo_before_the_care(
    make_scheduler: MakeScheduler, starts: Starts, cares: MagicMock
) -> None:
    scheduler = make_scheduler(slide_interval="300")
    scheduler.trigger(Care.CLEAN)
    scheduler.trigger(Trigger.NEXT_PHOTO)

    _, trigger = scheduler.wait(None)
    scheduler.turn(trigger)

    assert starts == [("prepare",)]
    cares.assert_not_called()
    scheduler.turn(scheduler.wait(None)[1])
    cares.assert_called_once_with(Care.CLEAN)


def test_nothing_replaces_a_power_off(
    make_scheduler: MakeScheduler, cares: MagicMock
) -> None:
    scheduler = make_scheduler()
    scheduler.trigger(Care.CLEAN)
    scheduler.trigger(Care.STORAGE)
    scheduler.trigger(Care.CLEAN)

    scheduler.care()

    cares.assert_called_once_with(Care.STORAGE)


def test_no_photo_while_the_power_goes_off(
    make_scheduler: MakeScheduler,
    starts: Starts,
    cares: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler_module, "POWER_OFF_WAIT", 0)
    scheduler = make_scheduler()

    def power_off(care: Care) -> bool:
        scheduler.trigger(Trigger.NEXT_PHOTO)  # e.g. a button pressed meanwhile
        return True

    cares.side_effect = power_off
    scheduler.frame.timetable.photo_changed(NOW)
    scheduler.trigger(Care.STORAGE)

    assert scheduler.care() is True

    assert scheduler.wait(0) == (False, None)
    assert starts == []
    scheduler.frame.timetable.load()
    assert scheduler.frame.timetable.changed is None  # a photo at the next start


def test_care_error_is_logged(
    make_scheduler: MakeScheduler, cares: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    cares.side_effect = ValueError("broken")
    scheduler = make_scheduler()
    scheduler.trigger(Care.CLEAN)

    assert scheduler.care() is True

    assert "Error cleaning the display: broken" in caplog.text


# ------------------------------------------------------------------------ hold


def test_hold_stops_the_changes_until_it_is_resumed(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(slide_interval="300", **ALWAYS)
    frame = scheduler.frame
    frame.on_trigger = scheduler.trigger
    frame.timetable.changed = datetime.now().astimezone() - timedelta(hours=1)

    frame.hold(FOREVER)
    assert scheduler.wait(None) == (False, None)
    scheduler.turn(None)

    assert starts == []
    assert frame.next_update is None
    assert scheduler.wait(0) == (False, None)
    scheduler.task(Trigger.NEXT_PHOTO)  # asked for: shown, on hold too
    assert starts == [("prepare",)]
    assert frame.held is True
    assert messages(caplog)[-1] == ON_HOLD

    frame.timetable.changed = datetime.now().astimezone() - timedelta(hours=1)
    frame.release()
    scheduler.turn(scheduler.wait(None)[1])
    assert starts == [("prepare",)] * 2
    assert TRIGGERED not in messages(caplog)  # nobody asked for a photo change


def test_check_wakes_the_scheduler_once(make_scheduler: MakeScheduler) -> None:
    scheduler = make_scheduler()

    scheduler.trigger(Wake.CHECK)

    assert scheduler._asked() is True
    scheduler.wait(None)
    assert scheduler._asked() is False


# --------------------------------------------------------- temporary content


def with_message(scheduler: PhotoScheduler, until: datetime) -> Content:
    content = Content(Kind.MESSAGE, until, "Dinner")
    scheduler.frame.temporary_file.save(content)
    return content


def test_temporary_content_is_shown(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(slide_interval="300")
    scheduler.frame.timetable.changed = NOW
    content = with_message(scheduler, NOW + timedelta(hours=1))

    scheduler.task(Trigger.TEMPORARY, now=NOW)

    assert starts == [("prepare", "--temporary")]
    assert scheduler.frame.timetable.changed == NOW  # the photo keeps its time
    assert scheduler.frame.temporary == content
    assert TEMPORARY.format("message", "2026-12-09 13:00") in messages(caplog)
    hdmi(scheduler.frame).set.assert_called_with(True)


def test_temporary_content_that_fails(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler()
    with_message(scheduler, NOW + timedelta(hours=1))
    starts.shown = False

    scheduler.task(Trigger.TEMPORARY, now=NOW)

    assert scheduler.frame.temporary is None  # the photo stays


@pytest.mark.parametrize("until", [None, NOW])
def test_no_temporary_content_to_show(
    make_scheduler: MakeScheduler, starts: Starts, until: datetime | None
) -> None:
    scheduler = make_scheduler()
    if until:
        with_message(scheduler, until)  # ended

    scheduler.task(Trigger.TEMPORARY, now=NOW)

    assert starts == []


def test_temporary_content_off_hours(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(working=False, allow_triggers="0")
    with_message(scheduler, NOW + timedelta(hours=1))

    scheduler.task(Trigger.TEMPORARY, now=NOW)

    assert starts == []
    assert scheduler.frame.temporary is None
    assert TEMPORARY_OFF_HOURS.format("message") in messages(caplog)


def test_temporary_content_off_hours_stays_on(
    make_scheduler: MakeScheduler, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    scheduler = make_scheduler(working=False, allow_triggers="1")
    clock = MagicMock(return_value=1000.0)
    monkeypatch.setattr("epiframe.service.scheduler.time.monotonic", clock)
    with_message(scheduler, NOW + timedelta(minutes=10))
    power = hdmi(scheduler.frame).set

    scheduler.task(Trigger.TEMPORARY, now=NOW)
    clock.return_value += 599
    scheduler.task(now=NOW + timedelta(seconds=599))

    assert starts == [("prepare", "--temporary")]
    power.assert_called_once_with(True)
    clock.return_value += 1
    scheduler.task(now=NOW + timedelta(seconds=599))  # its screen time is over
    power.assert_called_with(False)


def test_photo_changes_wait_for_the_temporary_content(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler(slide_interval="300")
    scheduler.frame.timetable.changed = NOW - timedelta(hours=1)  # due
    with_message(scheduler, NOW + timedelta(hours=1))

    scheduler.task(now=NOW)
    scheduler.task(Trigger.OVERLAYS, now=NOW)

    assert starts == []
    assert scheduler.pause(NOW) == CHECK
    assert scheduler.pause(NOW + timedelta(minutes=59, seconds=50)) == 10


def test_photo_asked_for_ends_the_temporary_content(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler()
    with_message(scheduler, NOW + timedelta(hours=1))

    scheduler.task(Trigger.NEXT_PHOTO, now=NOW)

    assert starts == [("prepare",)]
    assert scheduler.frame.temporary is None


def test_the_photo_comes_back(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(slide_interval="3600")
    scheduler.frame.timetable.changed = NOW - timedelta(minutes=30)
    scheduler.frame.clean_photo = lambda: True  # type: ignore[method-assign]
    with_message(scheduler, NOW)

    scheduler.task(now=NOW)

    assert starts == [("prepare", "--overlays")]
    assert scheduler.frame.temporary is None
    assert scheduler.frame.timetable.changed == NOW - timedelta(minutes=30)
    assert TEMPORARY_ENDED.format("message") in messages(caplog)
    assert scheduler.pause(NOW) == CHECK  # the photo's time again


@pytest.mark.parametrize(("clean", "shown"), [(False, True), (True, False)])
def test_the_photo_comes_back_without_new_overlays(
    make_scheduler: MakeScheduler,
    starts: Starts,
    cares: MagicMock,
    clean: bool,
    shown: bool,
) -> None:
    scheduler = make_scheduler(slide_interval="3600")
    scheduler.frame.timetable.changed = NOW
    scheduler.frame.clean_photo = lambda: clean  # type: ignore[method-assign]
    starts.shown = shown
    with_message(scheduler, NOW)

    scheduler.task(now=NOW)

    cares.assert_called_once_with(Care.SHOW)


def test_the_next_photo_when_its_time_has_passed(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler(slide_interval="300")
    scheduler.frame.timetable.changed = NOW - timedelta(hours=1)
    with_message(scheduler, NOW)

    scheduler.task(now=NOW)

    assert starts == [("prepare",)]
    assert scheduler.frame.temporary is None


def test_the_photo_comes_back_in_the_off_hours(
    make_scheduler: MakeScheduler, starts: Starts
) -> None:
    scheduler = make_scheduler(working=False, slide_interval="300")
    scheduler.frame.timetable.changed = NOW - timedelta(hours=1)  # due
    scheduler.frame.clean_photo = lambda: True  # type: ignore[method-assign]
    with_message(scheduler, NOW)

    scheduler.task(now=NOW)

    assert starts == [("prepare", "--overlays")]  # not a new photo at night
