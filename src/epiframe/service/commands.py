"""One list of the commands that change something on the frame.

A :class:`Command` is written once and shown wherever it is enabled: a button on
the WebUI *Tools* page (``button``), ``/api/action=<name>`` of the REST API
(``api``, listed by ``/api/get_commands``) and a command of the Telegram bot
with its menu entry (``bot``). The actions of plugins (``Plugin.add_action``)
are commands too.

What only shows something (the status, the photo, the log) stays with each
surface: the REST API answers JSON, the bot formats text and sends photos.

Every command has a :class:`Level`: what a user or an API key needs to run it.
Each surface runs a command with :func:`run_by`, which logs who ran it.
"""

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Protocol

from epiframe.core.audit import audit
from epiframe.core.logs import get_logger
from epiframe.plugins.base import Plugin
from epiframe.web.extensions import Action, Level

if TYPE_CHECKING:
    from epiframe.service.frame import Frame as ServiceFrame

log = get_logger("service")

OK = "OK"
BUSY = "The frame is changing the photo: try again when it is shown"
NOT_EPAPER = "Only for an e-Paper display"
LONGER_OFF = "Interval multiplication is disabled in configuration"
INVALID_NUMBER = "Invalid number"
LONGER = "Will be displayed {} time(s) longer ({} is max in configuration)"
LONGER_SUM = "Multiplication sum up if already set"
DISPLAY_STATE = "HDMI display: {}"
DISPLAY_WORD = "Wrong power {!r}, expected on, off or toggle"
ON = frozenset({"on", "1", "true", "yes"})
OFF = frozenset({"off", "0", "false", "no"})
TOGGLE = "toggle"
# a Telegram command: the plugin actions with other ids stay off the bot
BOT_NAME = re.compile(r"[a-z0-9_]{1,32}")


class Refused(Exception):
    """The command can't run now: ``message`` tells why."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class MissingArgument(Refused):
    """The command needs its argument (each surface tells how to give it)."""


class InvalidArgument(Refused):
    """The argument is wrong (``message`` tells why): not the frame's state."""


@dataclass(frozen=True)
class Argument:
    name: str  # e.g. "times"
    question: str  # asked when it is missing, e.g. "How many times longer?"


@dataclass(frozen=True)
class Button:
    """The WebUI button of a command."""

    label: str
    icon: str  # Bootstrap icon classes, e.g. "bi bi-skip-end"
    tools: bool = True  # in the list of the Tools page (False: shown on its own)


@dataclass(frozen=True)
class Command:
    name: str  # lowercase letters, digits and _ (a Telegram command)
    description: str
    level: Level
    # runs the command with the argument text ("" without) and returns the answer;
    # raises Refused when it can't run now
    run: Callable[[str], str]
    argument: Argument | None = None
    button: Button | None = None
    api: bool = True
    bot: bool = True
    # the command stops the service or the frame: answer before running it
    stops: bool = False
    plugin: str = ""  # the plugin that added it
    # whether the frame can use it now (no button for it otherwise)
    available: Callable[[], bool] = lambda: True


def run_by(command: Command, argument: str, who: str) -> str:
    """Run ``command`` for ``who`` (see :mod:`epiframe.core.audit`): logged before
    it runs, since a command that stops the service doesn't come back."""
    audit(who, f"command {command.name}" + (f" {argument}" if argument else ""))
    return command.run(argument)


def positive(argument: str) -> int:
    """The first word of ``argument`` as a number > 0."""
    words = argument.split(maxsplit=1)
    if not words:
        raise MissingArgument("")
    try:
        value = int(words[0])
    except ValueError:
        value = 0
    if value <= 0:
        raise InvalidArgument(INVALID_NUMBER)
    return value


class Commands:
    """The commands by name, in the order they were added."""

    def __init__(self, commands: Iterable[Command] = ()) -> None:
        self._commands: dict[str, Command] = {}
        for command in commands:
            self.add(command)

    def add(self, command: Command) -> None:
        if command.name in self._commands:
            raise ValueError(f"The command {command.name!r} exists already")
        self._commands[command.name] = command

    def get(self, name: str) -> Command | None:
        return self._commands.get(name)

    def __iter__(self) -> Iterator[Command]:
        return iter(self._commands.values())

    def for_api(self) -> list[Command]:
        return [command for command in self if command.api]

    def for_bot(self) -> list[Command]:
        return [command for command in self if command.bot]

    def buttons(self) -> list[Command]:
        return [command for command in self if command.button and command.available()]


# ------------------------------------------------------------------ the frame's


class Multiplier(Protocol):
    def read(self) -> int: ...

    def save(self, multiplier: int) -> None: ...


class Display(Protocol):
    def set(self, on: bool) -> None: ...

    def state(self) -> bool | None: ...


class Frame(Protocol):
    """What the commands need (:class:`epiframe.service.frame.Frame`)."""

    @property
    def hdmi(self) -> Display: ...

    @property
    def busy(self) -> bool: ...

    @property
    def interval_enabled(self) -> bool: ...

    @property
    def max_interval(self) -> int: ...

    @property
    def multiplier(self) -> Multiplier: ...

    @property
    def epaper(self) -> bool: ...

    def next_photo(self) -> None: ...

    def clean(self) -> None: ...

    def store(self) -> None: ...

    def reboot(self) -> None: ...

    def restart(self) -> None: ...

    def power_off(self) -> None: ...


def _done(action: Callable[[], object]) -> Callable[[str], str]:
    def run(_argument: str) -> str:
        action()
        return OK

    return run


def next_photo(frame: Frame, _argument: str) -> str:
    if frame.busy:  # it would change the photo twice
        raise Refused(BUSY)
    frame.next_photo()
    return OK


def clean(frame: Frame, _argument: str) -> str:
    _check_epaper(frame)
    if frame.busy:  # the new photo refreshes the panel anyway
        raise Refused(BUSY)
    frame.clean()
    return OK


def storage(frame: Frame, _argument: str) -> str:
    _check_epaper(frame)
    frame.store()
    return OK


def _check_epaper(frame: Frame) -> None:
    if not frame.epaper:
        raise Refused(NOT_EPAPER)


def longer(frame: Frame, argument: str) -> str:
    if not frame.interval_enabled:
        raise Refused(LONGER_OFF)
    value = positive(argument)
    current = max(frame.multiplier.read(), 0)
    maximum = frame.max_interval
    total = min(value + current, maximum)
    frame.multiplier.save(total)
    summed = f"\n{LONGER_SUM}" if current else ""
    return f"{OK}\n{LONGER.format(total, maximum)}{summed}"


def display(frame: Frame, argument: str) -> str:
    words = argument.lower().split(maxsplit=1)
    if not words:
        state = frame.hdmi.state()
        return DISPLAY_STATE.format("on" if state else "off or unknown")
    frame.hdmi.set(_power(words[0], frame))
    return OK


def _power(word: str, frame: Frame) -> bool:
    """The power ``word`` asks for; a display in an unknown state is on."""
    if word == TOGGLE:
        return frame.hdmi.state() is False
    if word not in ON | OFF:
        raise InvalidArgument(DISPLAY_WORD.format(word))
    return word in ON


def frame_commands(frame: Frame) -> list[Command]:
    """The commands of ePiframe itself."""
    return [
        Command(
            "next",
            "Show the next photo",
            Level.CONTROL,
            partial(next_photo, frame),
            button=Button("Next Photo", "bi bi-skip-end"),
        ),
        Command(
            "longer",
            "Show the current photo # times longer",
            Level.CONTROL,
            partial(longer, frame),
            argument=Argument("times", "How many times longer?"),
            button=Button("Show Longer", "bi bi-hourglass-split"),
        ),
        Command(
            "display",
            "Turn the HDMI display on or off (# = on/off/toggle), show its state",
            Level.CONTROL,
            partial(display, frame),
            argument=Argument("power", "On, off or toggle?"),
            api=False,  # the REST API has display_power
        ),
        Command(
            "clean",
            "Clean the e-Paper display (black, white, the photo again)",
            Level.CONTROL,
            partial(clean, frame),
            button=Button("Clean Display", "bi bi-stars"),
            available=lambda: frame.epaper,
        ),
        Command(
            "restart",
            "Restart the ePiframe service",
            Level.ADMIN,
            _done(frame.restart),
            button=Button("Restart Service", "bi bi-arrow-repeat"),
            stops=True,
        ),
        Command(
            "reboot",
            "Reboot the frame",
            Level.ADMIN,
            _done(frame.reboot),
            button=Button("Reboot", "bi bi-arrow-counterclockwise"),
            stops=True,
        ),
        Command(
            "poweroff",
            "Power off the frame",
            Level.ADMIN,
            _done(frame.power_off),
            # the Tools page shows it apart from the others
            button=Button("Power Off", "bi bi-power", tools=False),
            stops=True,
        ),
        Command(
            "storage",
            "Clear the e-Paper display to white and power off (to store the frame)",
            Level.ADMIN,
            partial(storage, frame),
            button=Button("Clear and Power Off", "bi bi-box-seam", tools=False),
            stops=True,
            available=lambda: frame.epaper,
        ),
    ]


def action_command(action: Action, plugin: str) -> Command:
    """The command of a plugin's action (``Plugin.add_action``)."""
    button = Button(action.label, action.icon) if action.button else None
    return Command(
        action.id,
        action.description or action.label,
        Level(action.level),
        _done(action.run),
        button=button,
        bot=BOT_NAME.fullmatch(action.id) is not None,
        plugin=plugin,
    )


def add_plugin_actions(
    commands: Commands, plugins: Iterable[Plugin], frame: "ServiceFrame"
) -> None:
    """Add the actions of ``plugins``; a broken plugin or a taken name is logged."""
    for plugin in plugins:
        try:
            for action in plugin.add_action(frame):
                commands.add(action_command(action, plugin.name))
        except Exception:  # a broken plugin must not stop the service
            log.exception("Plugin %s failed to add its actions", plugin.name)
