"""Bot commands, independent of the messenger.

:class:`Commands` runs a command line (``/longer 2``) against the frame and answers
through a :class:`Chat`; the Telegram part (:mod:`epiframe.bot.telegram`) only moves
messages and files. The commands that change something come from the frame's
command list (:mod:`epiframe.service.commands`, the ones with ``bot``); the bot
has its own only for what it shows (help, status, photos).
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Protocol

from epiframe.core import system
from epiframe.service import commands as frame_commands
from epiframe.service.commands import MissingArgument, Refused

OK_REP = frame_commands.OK
PROGRESS_REP = "Frame update already in progress"
LATER_REP = "Try again later"
SENDING_REP = "Sending photo to display"
PING_REP = "Pong"
ECHO_REP = "What to say? /echo #"
UNKNOWN_REP = "Unsupported command"
UNSUPPORTED_REP = "Content type unsupported"
ERROR_REP = "Error"
# the first line of /status (Busy: until the display shows the new photo)
BUSY_STATE = "State: Busy (changing the photo)"
IDLE_STATE = "State: Idle"
NOT_ALLOWED_REP = (
    "This chat is not allowed to control the frame.\n"
    "Add its id {} to chat_id in the [Telegram bot] section of the configuration."
)

HELLO_MSG = "ePiframe (e-Paper Raspberry Pi Photo Frame) Telegram bot"
UPLOAD_MSG = "Upload photo to display it on frame"
COMMANDS_MSG = "Commands:"
NEXT_UPDATE_MSG = "Next update:"

MEGABYTE = 1000 * 1000


@dataclass(frozen=True)
class Command:
    name: str
    description: str
    argument: bool = False

    @property
    def usage(self) -> str:
        return f"/{self.name} #" if self.argument else f"/{self.name}"


# the bot's own commands; the frame's commands follow them in the help and menu
COMMANDS = (
    Command("start", "Show help"),
    Command("help", "Show help"),
    Command("ping", "Ping frame"),
    Command("echo", "Say # text", argument=True),
    Command("status", "Show frame status"),
    Command("when", "Show next update time"),
    Command("current", "Show current photo"),
    Command("original", "Show current original photo"),
)


def bot_command(command: frame_commands.Command) -> Command:
    return Command(command.name, command.description, command.argument is not None)


def help_text(commands: Iterable[Command]) -> str:
    """The answer to ``/start`` and ``/help`` (Telegram Markdown)."""
    lines = (f"{command.usage} - {command.description}" for command in commands)
    return f"*{HELLO_MSG}*\n\n{COMMANDS_MSG}\n" + "\n".join(lines) + f"\n\n{UPLOAD_MSG}"


def parse(text: str) -> tuple[str, str]:
    """Split ``/Command@BotName the argument`` into ``("command", "the argument")``.

    The ``@BotName`` suffix (commands in group chats) is dropped and the name is
    lowercased; text that is not a command gives an empty name.
    """
    word, *rest = text.split(maxsplit=1) or [""]
    argument = "".join(rest).strip()
    if not word.startswith("/"):
        return "", argument
    return word[1:].split("@")[0].lower(), argument


class Chat(Protocol):
    """Where the answers go; ``who`` names the chat in the audit lines."""

    @property
    def who(self) -> str: ...

    def send_text(self, text: str, markdown: bool = False) -> None: ...

    def send_photo(self, path: Path) -> None: ...


class Frame(Protocol):
    """What the bot needs from the frame (:class:`epiframe.service.frame.Frame`)."""

    @property
    def token(self) -> str: ...

    @property
    def chat_id(self) -> str: ...

    @property
    def busy(self) -> bool: ...

    @property
    def metric(self) -> bool: ...

    @property
    def commands(self) -> frame_commands.Commands: ...

    def refresh(self) -> None: ...

    def redisplay(self) -> None: ...

    def download_file(self, extension: str) -> Path: ...

    def current_file(self) -> Path | None: ...

    def original_file(self) -> Path | None: ...

    def next_update_text(self) -> str: ...


Handler = Callable[[str, Chat], None]


def _megabytes(value: int) -> int:
    return round(value / MEGABYTE)


def _usage(label: str, usage: system.Usage) -> str:
    used, total = _megabytes(usage.used), _megabytes(usage.total)
    return f"{label}: {used} / {total} MB used ({usage.percent} %)"


def _memory(memory: system.Memory | None) -> list[str]:
    return [_usage("Memory", memory.ram), _usage("Swap", memory.swap)] if memory else []


def _uptime(value: timedelta | None) -> list[str]:
    return [f"Uptime: {value}"] if value else []


def _load(load: tuple[float, float, float] | None) -> list[str]:
    return ["Load: " + " ".join(f"{value:.2f}" for value in load)] if load else []


def _temperature(celsius: float | None, metric: bool) -> list[str]:
    if celsius is None:
        return []
    if metric:
        return [f"Temperature: {celsius:.1f} \N{DEGREE SIGN}C"]
    return [f"Temperature: {system.fahrenheit(celsius):.1f} \N{DEGREE SIGN}F"]


def status_lines(metric: bool, proc: Path, thermal: Path) -> list[str]:
    """Memory, swap, uptime, load and temperature; missing values are left out."""
    return [
        *_memory(system.memory(proc)),
        *_uptime(system.uptime(proc)),
        *_load(system.load_average(proc)),
        *_temperature(system.temperature(thermal), metric),
    ]


def _answer(command: frame_commands.Command, argument: str, chat: Chat) -> str | None:
    """What the bot answers to ``command`` (``None``: it answered already)."""
    try:
        answer = frame_commands.run_by(command, argument, chat.who)
    except MissingArgument:
        question = command.argument.question if command.argument else ""
        return f"{question} {bot_command(command).usage}".strip()
    except Refused as refused:
        return refused.message
    return None if command.stops else answer


class Commands:
    """Runs the bot's own commands and the frame's ones against ``frame``."""

    def __init__(
        self,
        frame: Frame,
        proc: Path = system.PROC_DIR,
        thermal: Path = system.THERMAL_FILE,
    ) -> None:
        self.frame = frame
        self.proc = proc
        self.thermal = thermal
        self.handlers: dict[str, Handler] = {
            "start": self.help,
            "help": self.help,
            "ping": self.ping,
            "echo": self.echo,
            "status": self.status,
            "when": self.when,
            "current": self.current,
            "original": self.original,
        }

    def menu(self) -> list[Command]:
        """The bot's commands and then the frame's ones (help, Telegram menu)."""
        frame = (bot_command(c) for c in self.frame.commands.for_bot())
        return [*COMMANDS, *(c for c in frame if c.name not in self.handlers)]

    def run(self, text: str, chat: Chat) -> None:
        name, argument = parse(text)
        if handler := self.handlers.get(name):
            handler(argument, chat)
            return
        command = self.frame.commands.get(name)
        if command is None or not command.bot:
            self.unknown(argument, chat)
            return
        self.run_command(command, argument, chat)

    @staticmethod
    def run_command(command: frame_commands.Command, argument: str, chat: Chat) -> None:
        if command.stops:  # the answer would not get out after it
            chat.send_text(OK_REP)
        answer = _answer(command, argument, chat)
        if answer is not None:
            chat.send_text(answer)

    def help(self, _argument: str, chat: Chat) -> None:
        chat.send_text(help_text(self.menu()), markdown=True)

    def ping(self, _argument: str, chat: Chat) -> None:
        chat.send_text(PING_REP)

    def echo(self, argument: str, chat: Chat) -> None:
        chat.send_text(argument or ECHO_REP)

    def status(self, _argument: str, chat: Chat) -> None:
        lines = status_lines(self.frame.metric, self.proc, self.thermal)
        state = BUSY_STATE if self.frame.busy else IDLE_STATE
        chat.send_text("\n".join([state, *lines]))

    def when(self, _argument: str, chat: Chat) -> None:
        chat.send_text(f"{NEXT_UPDATE_MSG}\n{self.frame.next_update_text()}")

    def current(self, _argument: str, chat: Chat) -> None:
        self._send_file(self.frame.current_file(), chat)

    def original(self, _argument: str, chat: Chat) -> None:
        self._send_file(self.frame.original_file(), chat)

    @staticmethod
    def _send_file(path: Path | None, chat: Chat) -> None:
        if path:
            chat.send_photo(path)
        else:
            chat.send_text(ERROR_REP)

    def unknown(self, _argument: str, chat: Chat) -> None:
        chat.send_text(UNKNOWN_REP)
