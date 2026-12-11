"""Runs the commands of the buttons on the frame (a thread of the service).

A button connects its GPIO pin to the ground (the pull-up resistor of the
Raspberry Pi is used). A press runs the command of the button through the command
registry, like the other surfaces, with a log line. A command that stops the
service or the frame runs only after holding the button for :data:`HOLD` seconds:
a button is easily pressed by accident.

The presses come in threads of ``gpiozero``; they only wait in a queue, the
commands run one after another in the thread of :meth:`FrameButtons.run`.

Changed settings end :meth:`FrameButtons.run`: the service starts it again.
"""

import queue
import threading
from collections.abc import Callable
from typing import Protocol

from epiframe.buttons.settings import ButtonSettings, read_buttons
from epiframe.core.logs import get_logger
from epiframe.service.commands import Command, Refused, run_by
from epiframe.service.frame import Frame

POLL = 2  # seconds between two looks at the settings and the stop
BOUNCE = 0.05  # seconds a contact has to be steady
HOLD = 3  # seconds

log = get_logger("buttons")


class Line(Protocol):
    """An open GPIO line of a button."""

    def close(self) -> None: ...


# (pin, hold it?, what a press does) -> the open line
OpenLine = Callable[[int, bool, Callable[[], None]], Line]


def open_line(pin: int, hold: bool, pressed: Callable[[], None]) -> Line:
    """Watch ``pin`` with ``gpiozero``; ``hold``: a press counts after
    :data:`HOLD` seconds."""
    # only on a Raspberry Pi, and loaded only when it is used
    from gpiozero import Button  # noqa: PLC0415

    button = Button(pin, bounce_time=BOUNCE, hold_time=HOLD)
    if hold:
        button.when_held = pressed
    else:
        button.when_pressed = pressed
    line: Line = button
    return line


class FrameButtons:
    """The buttons of the frame; :meth:`run` blocks until the service stops or
    the settings change."""

    def __init__(
        self,
        frame: Frame,
        stopping: threading.Event,
        open_line: OpenLine = open_line,
    ) -> None:
        self.frame = frame
        self.stopping = stopping
        self.buttons = read_buttons(frame.config)
        self._open_line = open_line
        self._lines: list[Line] = []
        self._presses: queue.Queue[tuple[ButtonSettings, Command]] = queue.Queue()

    def run(self) -> None:
        try:
            for button in self.buttons:
                self.watch(button)
            while not self.stopping.is_set() and not self.changed():
                self.step()
        finally:
            for line in self._lines:
                line.close()

    def watch(self, button: ButtonSettings) -> None:
        """Open the line of ``button``; a problem is logged, the others work."""
        command = self.frame.commands.get(button.command)
        if command is None:
            log.error(f"{button}: unknown command {button.command!r}")
            return
        press = (button, command)
        try:
            line = self._open_line(
                button.pin, command.stops, lambda: self._presses.put(press)
            )
        except Exception as error:  # e.g. the pin is busy, or no GPIO at all
            log.error(f"{button} doesn't work: {error}")
            return
        self._lines.append(line)
        how = f" (hold it for {HOLD} seconds)" if command.stops else ""
        log.info(f"{button}: {command.description}{how}")

    def changed(self) -> bool:
        """Whether the saved settings are others now."""
        self.frame.refresh()
        config = self.frame.config
        # the WebUI may have half of a change
        return not config.unsaved and read_buttons(config) != self.buttons

    def step(self) -> None:
        """Wait a moment for a press and run its command."""
        try:
            button, command = self._presses.get(timeout=POLL)
        except queue.Empty:
            return
        self.press(button, command)

    @staticmethod
    def press(button: ButtonSettings, command: Command) -> None:
        argument = button.argument if command.argument else ""
        try:
            run_by(command, argument, str(button))
        except Refused as refused:
            why = refused.message or "its argument is missing"
            log.warning(f"{button}: {command.name} refused: {why}")
        except Exception as error:
            log.error(f"{button}: error running {command.name}: {error}")
