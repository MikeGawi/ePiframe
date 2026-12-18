"""Telegram messages about the problems of the frame (``notify_chat_id``).

The service reports what goes wrong to :class:`Notifier`:

- an incident (:class:`Kind`): a failed photo change or a failed background
  indexing. It gets one message when it starts and one when it is resolved (the
  next photo is shown, the next indexing works); an incident that starts again
  within :data:`REPEAT_LIMIT` of the last message of its kind is not announced
  until that hour has passed, so a flapping problem doesn't flood the chat;
- an event, e.g. an unclean stop of the last run: one message;
- a problem of a plugin (:mod:`epiframe.plugins.problems`): one message once it
  has lasted the time the plugin chose (an hour by default), one when it ends.

The messages are sent by :meth:`Notifier.flush`, which the internet connection
check of the service calls every minute while the frame is online: a message
that can't be sent because the network is down is sent later. Out of the working
hours nothing is sent: what is still wrong at the wake-up (and what was resolved
after a message) comes in one message then; an incident that started and ended
in the night is left out.

The messages need the bot's ``token`` and ``notify_chat_id``, not the running
bot (``use_telebot``): they are only sent, nothing is read.
"""

import socket
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol

import telebot
from telebot.apihelper import ApiTelegramException

from epiframe.bot.telegram import allowed_chats, hide_token
from epiframe.core.logs import get_logger
from epiframe.plugins.problems import PluginState, ProblemStore

REPEAT_LIMIT = 60 * 60  # seconds between two problem messages of a kind
TIME_FORMAT = "%H:%M"
DATE_TIME_FORMAT = "%d.%m %H:%M"

PROBLEM_MARK = "\N{WARNING SIGN}\N{VARIATION SELECTOR-16}"
RESOLVED_MARK = "\N{WHITE HEAVY CHECK MARK}"
NIGHT_MARK = "\N{CRESCENT MOON}"

log = get_logger("notify")


class Kind(Enum):
    """An incident: ``(the problem, the resolution)`` texts."""

    PHOTO = ("the photo change failed", "the photo changes again")
    INDEX = (
        "the background photo indexing failed",
        "the background photo indexing works again",
    )

    @property
    def problem(self) -> str:
        return self.value[0]

    @property
    def resolution(self) -> str:
        return self.value[1]


UNCLEAN_STOP = (
    "the service stopped uncleanly (a power cut, a hang or a crash) and started"
    " again; its databases were checked"
)


class Frame(Protocol):
    """What the notifier needs from :class:`epiframe.service.frame.Frame`."""

    @property
    def token(self) -> str: ...

    @property
    def notify_chat_id(self) -> str: ...

    def working(self, now: datetime | None = None) -> bool: ...


Send = Callable[[str, int, str], None]  # (token, chat id, text)
PluginProblems = Callable[[], dict[str, PluginState]]  # by plugin folder


def send_message(token: str, chat_id: int, text: str) -> None:
    # no worker threads: they would stay behind after every message
    telebot.TeleBot(token, threaded=False).send_message(chat_id, text)


@dataclass
class Incident:
    kind: Kind
    since: datetime
    detail: str
    count: int = 1
    announced: bool = False

    def times(self) -> str:
        """``3 times since 14:05``, empty for a single failure."""
        if self.count == 1:
            return ""
        return f"{self.count} times since {self.since.strftime(TIME_FORMAT)}"

    def problem_text(self) -> str:
        text = self.kind.problem
        if self.detail:
            text += f": {self.detail}"
        times = self.times()
        return f"{text} ({times})" if times else text

    def resolution_text(self) -> str:
        times = self.times()
        return (
            f"{self.kind.resolution} (failed {times})"
            if times
            else self.kind.resolution
        )


def heading(host: str) -> str:
    return f"ePiframe ({host})" if host else "ePiframe"


class Notifier:
    """Collects the problems of ``frame`` and sends them with ``send``."""

    def __init__(
        self,
        frame: Frame,
        send: Send = send_message,
        clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        host: str | None = None,
        plugin_problems: PluginProblems | None = None,
    ) -> None:
        self.frame = frame
        self.send = send
        self.clock = clock
        self.host = socket.gethostname() if host is None else host
        self.plugin_problems = plugin_problems or ProblemStore().problems
        self._plugins: dict[str, str] = {}  # announced: plugin folder -> name
        self._lock = threading.Lock()
        self._incidents: dict[Kind, Incident] = {}
        self._notes: list[str] = []  # waiting texts: events, resolutions
        self._last_message: dict[Kind, datetime] = {}
        self._slept = False  # out of the working hours since the last message

    # ------------------------------------------------------- from the service

    def problem(self, kind: Kind, detail: str = "") -> None:
        """An incident of ``kind`` started or goes on (``detail``: the reason)."""
        with self._lock:
            incident = self._incidents.get(kind)
            if incident is None:
                self._incidents[kind] = Incident(kind, self.clock(), detail)
                return
            incident.count += 1
            incident.detail = detail or incident.detail

    def resolved(self, kind: Kind) -> None:
        """The incident of ``kind`` (if any) is over."""
        with self._lock:
            incident = self._incidents.pop(kind, None)
            if incident is not None and incident.announced:
                self._notes.append(f"{RESOLVED_MARK} {incident.resolution_text()}")

    def problems(self) -> dict[str, str]:
        """The incidents going on and the problems of the plugins: the problem,
        with its reason."""
        with self._lock:
            found = {i.kind.problem: i.detail for i in self._incidents.values()}
        for state in self.plugin_problems().values():
            found[f"plugin {state.name}"] = state.problem
        return found

    def event(self, text: str) -> None:
        """Something to tell once."""
        with self._lock:
            self._notes.append(f"{PROBLEM_MARK} {text}")

    # ---------------------------------------------- the network check thread

    def flush(self) -> None:
        """Send what waits (within the working hours, with ``notify_chat_id``)."""
        chats = allowed_chats(self.frame.notify_chat_id)
        token = self.frame.token
        if not chats or not token:
            self.clear()  # nothing piles up while it is off
            return
        now = self.clock()
        if not self.frame.working(now):
            self._slept = True
            return
        lines = self.take(now)
        if lines:
            self.deliver(token, chats, self.message(lines))
        self._slept = False

    def clear(self) -> None:
        with self._lock:
            self._notes.clear()
            self._plugins.clear()
            for incident in self._incidents.values():
                incident.announced = False

    def take(self, now: datetime) -> list[str]:
        """The waiting texts and the problems due to be announced (marked so)."""
        with self._lock:
            lines, self._notes = self._notes, []
            for incident in self._incidents.values():
                if not incident.announced and self.due(incident.kind, now):
                    incident.announced = True
                    self._last_message[incident.kind] = now
                    lines.append(f"{PROBLEM_MARK} {incident.problem_text()}")
        return lines + self.plugin_lines(now)

    def plugin_lines(self, now: datetime) -> list[str]:
        """The ended problems of the plugins announced before and the problems
        due to be announced (marked so)."""
        states = self.plugin_problems()
        return self._ended_plugins(states) + self._due_plugins(states, now)

    def _ended_plugins(self, states: dict[str, PluginState]) -> list[str]:
        ended = [folder for folder in self._plugins if folder not in states]
        return [
            f"{RESOLVED_MARK} plugin {self._plugins.pop(folder)} works again"
            for folder in ended
        ]

    def _due_plugins(self, states: dict[str, PluginState], now: datetime) -> list[str]:
        return [
            f"{PROBLEM_MARK} plugin {state.name}: {state.problem}"
            for folder, state in states.items()
            if self._announced(folder, state, now)
        ]

    def _announced(self, folder: str, state: PluginState, now: datetime) -> bool:
        """Whether the problem of the plugin in ``folder`` is to be announced now
        (then it is marked so)."""
        if folder in self._plugins or not state.due(now):
            return False
        self._plugins[folder] = state.name
        return True

    def due(self, kind: Kind, now: datetime) -> bool:
        last = self._last_message.get(kind)
        return last is None or (now - last).total_seconds() >= REPEAT_LIMIT

    def message(self, lines: list[str]) -> str:
        """One message: the lines below the name of the frame (after the off
        hours: what happened since the frame went to sleep)."""
        title = heading(self.host)
        if self._slept:
            title = f"{NIGHT_MARK} {title}, since the frame went to sleep:"
        return "\n".join([title, *lines])

    def deliver(self, token: str, chats: Iterable[int], text: str) -> None:
        """Send ``text`` to ``chats``; when no chat got it because of the
        network, it waits for the next flush."""
        results = [self.send_to(token, chat, text) for chat in sorted(chats)]
        if Delivery.RETRY in results and Delivery.SENT not in results:
            with self._lock:
                self._notes.insert(0, text.split("\n", 1)[1])  # without the title

    def send_to(self, token: str, chat: int, text: str) -> "Delivery":
        """Send ``text`` to ``chat``. Telegram's refusals (a wrong chat id, a
        removed bot) are only logged; other errors (the network) are retried."""
        try:
            self.send(token, chat, text)
        except ApiTelegramException as error:
            message = hide_token(str(error), token)
            log.error("Telegram notification to chat %s refused: %s", chat, message)
            return Delivery.REFUSED
        except Exception as error:
            message = hide_token(str(error), token)
            log.warning("Telegram notification not sent yet: %s", message)
            return Delivery.RETRY
        return Delivery.SENT


class Delivery(Enum):
    SENT = "sent"
    REFUSED = "refused"
    RETRY = "retry"
