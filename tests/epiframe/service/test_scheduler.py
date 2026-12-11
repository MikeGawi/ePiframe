import logging
import threading
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from epiframe.config import paths
from epiframe.service import scheduler as scheduler_module
from epiframe.service.frame import Care, Frame, Trigger, timestamp_text
from epiframe.service.published import read_published
from epiframe.service.scheduler import (
    IDLE_CHECK,
    MULTIPLIED,
    NO_NEXT,
    SLEEP_NOTICE_EVERY,
    SLEEPING,
    STARTING,
    TRIGGERED,
    PhotoScheduler,
)
from tests.epiframe.service.conftest import MakeFrame

HDMI = {"display_type": "HDMI", "control_display_power": "1"}


class Starts(list[tuple[str, ...]]):
    """Records the ``start_refresh`` calls; :attr:`event` is set on each."""

    def __init__(self) -> None:
        super().__init__()
        self.event = threading.Event()

    def __call__(self, arguments: Sequence[str]) -> None:
        self.append(tuple(arguments))
        self.event.set()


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


def test_task_changes_the_photo(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(slide_interval="300")

    assert scheduler.task() == 300

    assert starts == [("prepare",)]
    hdmi(scheduler.frame).set.assert_called_once_with(True)
    assert STARTING in messages(caplog)
    assert scheduler.frame.next_update is not None
    assert messages(caplog)[-1].endswith(timestamp_text(scheduler.frame.next_update))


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


def test_announce_publishes_the_first_change(make_scheduler: MakeScheduler) -> None:
    Path(paths.STATUS_FILE).parent.mkdir()
    scheduler = make_scheduler()
    now = datetime(2026, 12, 5, 18, 46, 20).astimezone()

    scheduler.announce(10, now)

    # epiframe status knows the service runs while the first change runs
    expected = now + timedelta(seconds=10)
    assert scheduler.frame.next_update == expected
    published = read_published()
    assert published is not None
    assert published.next_update == expected


def test_announce_without_the_schedule(make_scheduler: MakeScheduler) -> None:
    Path(paths.STATUS_FILE).parent.mkdir()
    scheduler = make_scheduler(scheduled=False)

    scheduler.announce(10)

    assert scheduler.frame.next_update is None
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


def test_trigger_arguments(make_scheduler: MakeScheduler, starts: Starts) -> None:
    scheduler = make_scheduler()

    scheduler.task(Trigger.REDISPLAY)

    assert starts == [("prepare", "--again")]


def test_off_hours(
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(working=False)

    delays = [scheduler.task() for _ in range(SLEEP_NOTICE_EVERY + 1)]

    assert delays == [IDLE_CHECK] * (SLEEP_NOTICE_EVERY + 1)
    assert starts == []
    hdmi(scheduler.frame).set.assert_called_with(False)
    assert messages(caplog).count(SLEEPING) == 2  # first and 11th check
    assert "Next update" not in caplog.text


def test_sleep_notice_starts_again_after_work(
    make_scheduler: MakeScheduler, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(working=False, allow_triggers="1")
    scheduler.task()
    scheduler.task(Trigger.NEXT_PHOTO)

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
    make_scheduler: MakeScheduler, starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = make_scheduler(interval_mult="1", slide_interval="300")
    scheduler.frame.multiplier.save(3)  # the photo stays 3 intervals

    assert scheduler.task() == 300
    assert scheduler.task() == 300
    assert scheduler.task() == 300

    assert starts == [("prepare",)]  # after two more intervals
    assert messages(caplog).count(MULTIPLIED) == 2
    assert scheduler.frame.multiplier.read() == 0
    assert not scheduler.frame.multiplier.path.exists()


def test_multiplier_disabled(make_scheduler: MakeScheduler, starts: Starts) -> None:
    scheduler = make_scheduler(interval_mult="0")
    scheduler.frame.multiplier.save(2)

    scheduler.task()

    assert starts == [("prepare",)]
    assert scheduler.frame.multiplier.read() == 2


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

    assert scheduler.safe_task() == IDLE_CHECK

    assert "Error changing the photo: broken" in caplog.text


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
    scheduler = make_scheduler()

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

    def update(arguments: Sequence[str]) -> None:
        calls.append(tuple(arguments))
        running.set()
        assert finish.wait(10)  # the update runs (the scheduler waits for it)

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
    assert scheduler.turn(None, 123.0) == 123.0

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
    due = scheduler.turn(trigger, 0)

    assert starts == [("prepare",)]
    cares.assert_not_called()
    assert scheduler.turn(scheduler.wait(None)[1], due) == due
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
    scheduler.trigger(Care.STORAGE)

    assert scheduler.care() is True

    assert scheduler.wait(0) == (False, None)
    assert starts == []


def test_care_error_is_logged(
    make_scheduler: MakeScheduler, cares: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    cares.side_effect = ValueError("broken")
    scheduler = make_scheduler()
    scheduler.trigger(Care.CLEAN)

    assert scheduler.care() is True

    assert "Error cleaning the display: broken" in caplog.text
