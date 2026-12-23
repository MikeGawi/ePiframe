"""The notifications about the frame (Telegram messages, webhooks).

The service reports what happens to :class:`Notifier`:

- an incident (:class:`Kind`): a failed photo change or background indexing, an
  almost full disk, a hot Raspberry Pi. It gets one message when it starts and one
  when it is resolved (the next photo is shown, the next indexing works); an
  incident that starts again within :data:`REPEAT_LIMIT` of the last message of its
  kind is not announced until that hour has passed, so a flapping problem doesn't
  flood the chat;
- an event, e.g. an unclean stop of the last run: one message;
- a problem of a plugin (:mod:`epiframe.plugins.problems`): one message once it
  has lasted the time the plugin chose (an hour by default), one when it ends.

The messages are sent by :meth:`Notifier.flush`, which the internet connection
check of the service calls every minute while the frame is online: a message
that can't be sent because the network is down is sent later. Out of the working
hours nothing is sent: what is still wrong at the wake-up (and what was resolved
after a message) comes then; an incident that started and ended in the night is
left out.

Every enabled channel (:mod:`epiframe.notify.telegram`,
:mod:`epiframe.notify.webhook`) gets the same messages and keeps those it can't
deliver yet.
"""

import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol

from epiframe.notify import telegram, webhook
from epiframe.notify.message import PHOTO_SHOWN, Message, State
from epiframe.plugins.problems import PluginState, ProblemStore

PLUGIN = "plugin"  # the event of the problems of plugins
REPEAT_LIMIT = 60 * 60  # seconds between two problem messages of a kind
TIME_FORMAT = "%H:%M"

NIGHT_MARK = "\N{CRESCENT MOON}"


class Kind(Enum):
    """An incident: the problem, the resolution, the name of the event."""

    PHOTO = ("the photo change failed", "the photo changes again", "photo_change")
    INDEX = (
        "the background photo indexing failed",
        "the background photo indexing works again",
        "indexing",
    )
    DISK = ("the disk is almost full", "the disk has space again", "disk")
    HEAT = (
        "the Raspberry Pi is too hot and slows down",
        "the temperature of the Raspberry Pi is fine again",
        "temperature",
    )

    @property
    def problem(self) -> str:
        return self.value[0]

    @property
    def resolution(self) -> str:
        return self.value[1]

    @property
    def event(self) -> str:
        return self.value[2]


UNCLEAN_STOP = (
    "the service stopped uncleanly (a power cut, a hang or a crash) and started"
    " again; its databases were checked"
)


class Frame(telegram.Frame, webhook.Frame, Protocol):
    """What the notifier needs from :class:`epiframe.service.frame.Frame`."""

    @property
    def webhook_photo(self) -> bool: ...

    def working(self, now: datetime | None = None) -> bool: ...


PluginProblems = Callable[[], dict[str, PluginState]]  # by plugin folder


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
    """Collects the problems of ``frame`` and sends them by its channels
    (``send``: to Telegram)."""

    def __init__(
        self,
        frame: Frame,
        send: telegram.Send = telegram.send_message,
        clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        host: str | None = None,
        plugin_problems: PluginProblems | None = None,
    ) -> None:
        self.frame = frame
        self.clock = clock
        self.host = socket.gethostname() if host is None else host
        self.channels = (
            telegram.TelegramChannel(frame, send),
            webhook.WebhookChannel(frame, self.host),
        )
        self.plugin_problems = plugin_problems or ProblemStore().problems
        self._plugins: dict[str, str] = {}  # announced: plugin folder -> name
        self._lock = threading.Lock()
        self._incidents: dict[Kind, Incident] = {}
        self._notes: list[Message] = []  # waiting: events, resolutions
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
                self._notes.append(self._resolution(incident))

    def drop(self, kind: Kind) -> None:
        """Forget the incident of ``kind``: nobody wants to know any more."""
        with self._lock:
            self._incidents.pop(kind, None)

    def _resolution(self, incident: Incident) -> Message:
        text = incident.resolution_text()
        return Message(incident.kind.event, State.RESOLVED, text, self.clock())

    def problems(self) -> dict[str, str]:
        """The incidents going on and the problems of the plugins: the problem,
        with its reason."""
        with self._lock:
            found = {i.kind.problem: i.detail for i in self._incidents.values()}
        for state in self.plugin_problems().values():
            found[f"plugin {state.name}"] = state.problem
        return found

    def event(
        self, event: str, text: str, state: State = State.INFO, detail: str = ""
    ) -> None:
        """Something to tell once."""
        with self._lock:
            self._notes.append(Message(event, state, text, self.clock(), detail))

    def photo_shown(self) -> None:
        """A photo is on the display (for the webhook, ``webhook_photo``)."""
        if self.frame.webhook_photo and self.frame.webhook_url:
            self.event(PHOTO_SHOWN, "a photo is on the display")

    # ---------------------------------------------- the network check thread

    def flush(self) -> None:
        """Send what waits (within the working hours) by the enabled channels."""
        channels = self._enabled_channels()
        if not channels:
            self.clear()  # nothing piles up while it is off
            return
        now = self.clock()
        if not self.frame.working(now):
            self._slept = True
            return
        messages = self.take(now)
        for channel in channels:
            channel.deliver(messages, self.title())
        self._slept = False

    def _enabled_channels(
        self,
    ) -> list[telegram.TelegramChannel | webhook.WebhookChannel]:
        """The channels to send by; what waits in the others is forgotten."""
        for channel in self.channels:
            if not channel.enabled:
                channel.clear()
        return [channel for channel in self.channels if channel.enabled]

    def clear(self) -> None:
        with self._lock:
            self._notes.clear()
            self._plugins.clear()
            for incident in self._incidents.values():
                incident.announced = False

    def take(self, now: datetime) -> list[Message]:
        """What waits and the problems due to be announced (marked so)."""
        with self._lock:
            messages, self._notes = self._notes, []
            for incident in self._incidents.values():
                if not incident.announced and self.due(incident.kind, now):
                    incident.announced = True
                    self._last_message[incident.kind] = now
                    messages.append(
                        Message(
                            incident.kind.event,
                            State.PROBLEM,
                            incident.problem_text(),
                            incident.since,
                            incident.detail,
                        )
                    )
        states = self.plugin_problems()
        return messages + self._ended_plugins(states) + self._due_plugins(states, now)

    def _ended_plugins(self, states: dict[str, PluginState]) -> list[Message]:
        """The ended problems of the plugins announced before."""
        ended = [folder for folder in self._plugins if folder not in states]
        names = [self._plugins.pop(folder) for folder in ended]
        return [
            Message(
                PLUGIN, State.RESOLVED, f"plugin {name} works again", self.clock(), name
            )
            for name in names
        ]

    def _due_plugins(
        self, states: dict[str, PluginState], now: datetime
    ) -> list[Message]:
        """The problems of the plugins due to be announced (marked so)."""
        return [
            Message(
                PLUGIN,
                State.PROBLEM,
                f"plugin {state.name}: {state.problem}",
                state.since or now,
                state.name,
            )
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

    def title(self) -> str:
        """The name of the frame (after the off hours: the messages are about
        what happened since the frame went to sleep)."""
        title = heading(self.host)
        if self._slept:
            return f"{NIGHT_MARK} {title}, since the frame went to sleep:"
        return title
