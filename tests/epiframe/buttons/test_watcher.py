import logging
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from gpiozero import Device
from gpiozero.pins.mock import MockFactory

from epiframe.buttons import watcher
from epiframe.buttons.watcher import FrameButtons, open_line
from epiframe.service.commands import BUSY, Command, Refused
from epiframe.service.frame import Frame, Trigger
from epiframe.web.extensions import Level
from tests.epiframe.service.conftest import MakeFrame, write_config


class Lines:
    """Opens lines that a test presses."""

    def __init__(self) -> None:
        self.pressed: dict[int, Callable[[], None]] = {}
        self.held: dict[int, bool] = {}
        self.closed = 0
        self.busy: set[int] = set()

    def __call__(self, pin: int, hold: bool, pressed: Callable[[], None]) -> "Lines":
        if pin in self.busy:
            raise OSError("GPIO busy")
        self.pressed[pin] = pressed
        self.held[pin] = hold
        return self

    def close(self) -> None:
        self.closed += 1


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr(watcher, "POLL", 0.01)
    caplog.set_level(logging.INFO, logger="epiframe")


@pytest.fixture
def lines() -> Lines:
    return Lines()


def make_buttons(frame: Frame, lines: Lines) -> FrameButtons:
    buttons = FrameButtons(frame, threading.Event(), lines)
    for button in buttons.buttons:
        buttons.watch(button)
    return buttons


def test_press(
    make_frame: MakeFrame,
    lines: Lines,
    triggers: list[Trigger],
    caplog: pytest.LogCaptureFixture,
) -> None:
    buttons = make_buttons(make_frame(use_buttons="1"), lines)

    lines.pressed[5]()
    lines.pressed[6]()
    assert triggers == []  # not in the thread of the press
    buttons.step()
    buttons.step()
    buttons.step()  # nothing pressed

    assert triggers == [Trigger.NEXT_PHOTO]
    assert buttons.frame.multiplier.read() == 2
    assert caplog.messages == [
        "Button A (GPIO 5): Show the next photo",
        "Button B (GPIO 6): Show the current photo # times longer",
        "Button A (GPIO 5): command next",
        "Button B (GPIO 6): command longer 2",
    ]


def test_dangerous_commands_have_to_be_held(
    make_frame: MakeFrame, lines: Lines, caplog: pytest.LogCaptureFixture
) -> None:
    make_buttons(make_frame(use_buttons="1", button_b="poweroff"), lines)

    assert lines.held == {5: False, 6: True}
    assert "Button B (GPIO 6): Power off the frame (hold it for 3 seconds)" in (
        caplog.messages
    )


def test_display_toggle(make_frame: MakeFrame, lines: Lines) -> None:
    frame = make_frame(use_buttons="1", button_a="display toggle")
    hdmi: Any = frame.hdmi
    buttons = make_buttons(frame, lines)

    for state in (True, False, None):  # unknown: on
        hdmi.state.return_value = state
        lines.pressed[5]()
        buttons.step()

    assert [entry.args[0] for entry in hdmi.set.call_args_list] == [False, True, False]


def test_a_button_that_does_not_work(
    make_frame: MakeFrame, lines: Lines, caplog: pytest.LogCaptureFixture
) -> None:
    lines.busy.add(5)

    make_buttons(
        make_frame(use_buttons="1", button_c="nothing", button_c_pin="16"), lines
    )

    assert list(lines.pressed) == [6]  # the others work
    assert "Button A (GPIO 5) doesn't work: GPIO busy" in caplog.messages
    assert "Button C (GPIO 16): unknown command 'nothing'" in caplog.messages


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (Refused(BUSY), f"next refused: {BUSY}"),
        (Refused(""), "next refused: its argument is missing"),
        (RuntimeError("bug"), "error running next: bug"),
    ],
)
def test_command_problems(
    error: Exception,
    message: str,
    make_frame: MakeFrame,
    lines: Lines,
    caplog: pytest.LogCaptureFixture,
) -> None:
    buttons = FrameButtons(make_frame(use_buttons="1"), threading.Event(), lines)
    command = Command("next", "", Level.CONTROL, MagicMock(side_effect=error))

    buttons.press(buttons.buttons[0], command)

    assert caplog.messages[-1] == f"Button A (GPIO 5): {message}"


def test_run_until_the_stop(make_frame: MakeFrame, lines: Lines) -> None:
    buttons = FrameButtons(make_frame(use_buttons="1"), threading.Event(), lines)
    run = MagicMock(side_effect=lambda *_: buttons.stopping.set())
    command = Command("next", "", Level.CONTROL, run)
    buttons._presses.put((buttons.buttons[0], command))

    buttons.run()  # returns

    run.assert_called_once()
    assert lines.closed == 2


def test_changed_settings_end_the_run(make_frame: MakeFrame, lines: Lines) -> None:
    frame = make_frame(use_buttons="1")
    buttons = FrameButtons(frame, threading.Event(), lines)
    frame.config.set("button_a", "half")
    assert not buttons.changed()  # not saved yet

    write_config(frame.config_file, use_buttons="1", button_a="longer 3")
    frame._config_time = None  # the same second
    buttons.run()  # returns

    assert lines.closed == 2


# ------------------------------------------------------------- simulated pins


@pytest.fixture
def pins(monkeypatch: pytest.MonkeyPatch) -> Iterator[MockFactory]:
    factory = MockFactory()
    monkeypatch.setattr(Device, "pin_factory", factory)
    monkeypatch.setattr(watcher, "BOUNCE", None)  # the mock has no debouncing
    yield factory
    factory.reset()


def test_gpio_press(pins: MockFactory) -> None:
    presses: list[None] = []

    line = open_line(5, False, lambda: presses.append(None))
    pins.pin(5).drive_low()  # pressed: connected to the ground
    pins.pin(5).drive_high()

    assert len(presses) == 1
    line.close()


def test_gpio_hold(pins: MockFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(watcher, "HOLD", 0.1)
    held = threading.Event()

    line = open_line(5, True, held.set)
    pins.pin(5).drive_low()
    pins.pin(5).drive_high()  # too short
    time.sleep(0.15)
    assert not held.is_set()
    pins.pin(5).drive_low()

    assert held.wait(5)
    line.close()
