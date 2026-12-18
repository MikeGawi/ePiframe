import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from telebot.apihelper import ApiTelegramException

from epiframe.bot import notify
from epiframe.bot.notify import UNCLEAN_STOP, Incident, Kind, Notifier, heading
from epiframe.plugins.problems import PluginState, ProblemStore

TOKEN = "123456:SECRET-token"  # noqa: S105 (fake)
MORNING = datetime(2026, 12, 8, 7, 0)


class FakeFrame:
    def __init__(self) -> None:
        self.token = TOKEN
        self.notify_chat_id = "5"
        self.awake = True

    def working(self, now: datetime | None = None) -> bool:
        return self.awake


class Clock:
    def __init__(self) -> None:
        self.now = MORNING

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)


@pytest.fixture
def frame() -> FakeFrame:
    return FakeFrame()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def sent() -> list[tuple[str, int, str]]:
    return []


@pytest.fixture
def notifier(
    frame: FakeFrame, clock: Clock, sent: list[tuple[str, int, str]]
) -> Notifier:
    def send(token: str, chat: int, text: str) -> None:
        sent.append((token, chat, text))

    return Notifier(frame, send, clock, host="frame")


def texts(sent: list[tuple[str, int, str]]) -> list[str]:
    return [text for _token, _chat, text in sent]


def test_problem_and_resolution(
    notifier: Notifier, clock: Clock, sent: list[tuple[str, int, str]]
) -> None:
    notifier.problem(Kind.PHOTO, "Google Drive: invalid_grant")
    notifier.flush()
    clock.advance(5)
    notifier.problem(Kind.PHOTO, "")  # goes on: no new message, the reason is kept
    notifier.flush()
    notifier.resolved(Kind.PHOTO)
    notifier.flush()
    notifier.flush()  # nothing more

    assert sent[0][:2] == (TOKEN, 5)
    assert texts(sent) == [
        "ePiframe (frame)\n\N{WARNING SIGN}\N{VARIATION SELECTOR-16} the photo change"
        " failed: Google Drive: invalid_grant",
        "ePiframe (frame)\n\N{WHITE HEAVY CHECK MARK} the photo changes again"
        " (failed 2 times since 07:00)",
    ]


def test_new_reason_of_a_running_incident(notifier: Notifier) -> None:
    notifier.problem(Kind.INDEX, "first")
    notifier.problem(Kind.INDEX, "second")

    assert notifier._incidents[Kind.INDEX].detail == "second"


def test_resolution_of_an_unannounced_incident(
    notifier: Notifier, frame: FakeFrame, sent: list[tuple[str, int, str]]
) -> None:
    frame.awake = False
    notifier.problem(Kind.PHOTO, "x")
    notifier.flush()
    notifier.resolved(Kind.PHOTO)  # started and ended in the night
    notifier.resolved(Kind.INDEX)  # not even started
    frame.awake = True
    notifier.flush()

    assert sent == []


def test_problems_going_on(notifier: Notifier) -> None:
    notifier.problem(Kind.PHOTO, "No photos")
    notifier.problem(Kind.INDEX)
    notifier.resolved(Kind.INDEX)

    assert notifier.problems() == {Kind.PHOTO.problem: "No photos"}


def test_repeated_problem_waits_an_hour(
    notifier: Notifier, clock: Clock, sent: list[tuple[str, int, str]]
) -> None:
    notifier.problem(Kind.PHOTO, "offline")
    notifier.flush()
    notifier.resolved(Kind.PHOTO)
    clock.advance(10)
    notifier.problem(Kind.PHOTO, "offline")  # again within the hour: waits
    notifier.flush()
    assert len(sent) == 2  # the problem and its resolution
    clock.advance(50)
    notifier.flush()

    assert texts(sent)[2].endswith("the photo change failed: offline")


def test_off_hours_collect_until_the_wake_up(
    notifier: Notifier,
    frame: FakeFrame,
    clock: Clock,
    sent: list[tuple[str, int, str]],
) -> None:
    notifier.problem(Kind.PHOTO, "offline")
    notifier.flush()
    frame.awake = False
    notifier.resolved(Kind.PHOTO)
    notifier.event(UNCLEAN_STOP)
    notifier.problem(Kind.INDEX, "the local folder is missing")
    notifier.problem(Kind.INDEX, "the local folder is missing")
    notifier.flush()
    assert len(sent) == 1
    frame.awake = True
    notifier.flush()
    clock.advance(61)
    notifier.problem(Kind.PHOTO, "y")
    notifier.flush()  # awake now: the usual title

    assert texts(sent)[1] == (
        "\N{CRESCENT MOON} ePiframe (frame), since the frame went to sleep:\n"
        "\N{WHITE HEAVY CHECK MARK} the photo changes again\n"
        f"\N{WARNING SIGN}\N{VARIATION SELECTOR-16} {UNCLEAN_STOP}\n"
        "\N{WARNING SIGN}\N{VARIATION SELECTOR-16} the background photo indexing"
        " failed: the local folder is missing (2 times since 07:00)"
    )
    assert texts(sent)[2].startswith("ePiframe (frame)\n")


def test_off_without_chats_or_token(
    notifier: Notifier, frame: FakeFrame, sent: list[tuple[str, int, str]]
) -> None:
    notifier.event(UNCLEAN_STOP)
    notifier.problem(Kind.PHOTO, "x")
    frame.notify_chat_id = ""
    notifier.flush()
    frame.notify_chat_id, frame.token = "5", ""
    notifier.flush()
    frame.token = TOKEN
    notifier.flush()  # turned on: only what is still wrong

    assert texts(sent) == [
        "ePiframe (frame)\n\N{WARNING SIGN}\N{VARIATION SELECTOR-16} the photo change"
        " failed: x"
    ]


def test_several_chats(
    notifier: Notifier, frame: FakeFrame, sent: list[tuple[str, int, str]]
) -> None:
    frame.notify_chat_id = "7, -3"
    notifier.event("x")
    notifier.flush()

    assert [chat for _token, chat, _text in sent] == [-3, 7]


def test_network_error_retries(
    frame: FakeFrame, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    send = MagicMock(side_effect=[OSError(f"no route to /bot{TOKEN}/"), None])
    notifier = Notifier(frame, send, clock, host="frame")
    notifier.problem(Kind.PHOTO, "offline")

    notifier.flush()
    notifier.flush()

    assert send.call_args_list[0] == send.call_args_list[1]
    assert "Telegram notification not sent yet: no route to /bot<token>/" in caplog.text
    assert TOKEN not in caplog.text


def refusal(result: dict[str, object]) -> ApiTelegramException:
    error: ApiTelegramException = ApiTelegramException(  # type: ignore[no-untyped-call]
        "sendMessage", MagicMock(), result
    )
    return error


def test_refused_chat_is_dropped(
    frame: FakeFrame, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    refused = refusal({"error_code": 400, "description": "chat not found"})
    send = MagicMock(side_effect=[refused, None])
    frame.notify_chat_id = "1,2"
    notifier = Notifier(frame, send, clock, host="frame")
    notifier.event("x")

    notifier.flush()
    notifier.flush()

    assert send.call_count == 2  # chat 2 got it; nothing to send again
    assert "Telegram notification to chat 1 refused" in caplog.text


def test_failed_everywhere_but_refused_somewhere(
    frame: FakeFrame, clock: Clock
) -> None:
    refused = refusal({"error_code": 403, "description": "blocked"})
    send = MagicMock(side_effect=[refused, OSError("offline"), refused, None])
    frame.notify_chat_id = "1,2"
    notifier = Notifier(frame, send, clock, host="frame")
    notifier.event("x")

    notifier.flush()  # chat 1 refused, chat 2 offline: again later
    notifier.flush()

    assert send.call_count == 4


def test_incident_texts() -> None:
    incident = Incident(Kind.INDEX, MORNING, "")

    assert incident.problem_text() == "the background photo indexing failed"
    assert incident.resolution_text() == "the background photo indexing works again"


def test_heading() -> None:
    assert heading("frame") == "ePiframe (frame)"
    assert heading("") == "ePiframe"


def test_defaults(frame: FakeFrame) -> None:
    with patch("socket.gethostname", return_value="pi"):
        notifier = Notifier(frame)

    assert notifier.host == "pi"
    assert notifier.send is notify.send_message
    assert notifier.clock().tzinfo is not None


def test_send_message() -> None:
    with patch("telebot.TeleBot") as bot:
        notify.send_message(TOKEN, 5, "hello")

    bot.assert_called_once_with(TOKEN, threaded=False)
    bot.return_value.send_message.assert_called_once_with(5, "hello")


@pytest.fixture(autouse=True)
def warnings(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="epiframe")


class PluginProblems:
    def __init__(self) -> None:
        self.states: dict[str, PluginState] = {}

    def __call__(self) -> dict[str, PluginState]:
        return dict(self.states)


def test_plugin_problem_after_its_time(
    frame: FakeFrame, clock: Clock, sent: list[tuple[str, int, str]]
) -> None:
    states = PluginProblems()
    notifier = Notifier(
        frame, lambda *args: sent.append(args), clock, "f", plugin_problems=states
    )
    states.states["cal"] = PluginState("Calendar", "No connection", MORNING)
    notifier.flush()
    clock.advance(60)
    notifier.flush()
    notifier.flush()  # announced once
    del states.states["cal"]
    notifier.flush()

    assert texts(sent) == [
        "ePiframe (f)\n\N{WARNING SIGN}\N{VARIATION SELECTOR-16} plugin Calendar:"
        " No connection",
        "ePiframe (f)\n\N{WHITE HEAVY CHECK MARK} plugin Calendar works again",
    ]


def test_plugin_problem_shown_at_once(frame: FakeFrame) -> None:
    states = PluginProblems()
    notifier = Notifier(frame, MagicMock(), host="f", plugin_problems=states)
    states.states["cal"] = PluginState("Calendar", "No connection", MORNING)
    notifier.problem(Kind.PHOTO, "offline")

    assert notifier.problems() == {
        Kind.PHOTO.problem: "offline",
        "plugin Calendar": "No connection",
    }


def test_plugin_problems_forgotten_when_off(
    frame: FakeFrame, clock: Clock, sent: list[tuple[str, int, str]]
) -> None:
    states = PluginProblems()
    notifier = Notifier(
        frame, lambda *args: sent.append(args), clock, "f", plugin_problems=states
    )
    states.states["cal"] = PluginState("Calendar", "x", MORNING, timedelta())
    notifier.flush()
    frame.notify_chat_id = ""
    notifier.flush()
    frame.notify_chat_id = "5"
    notifier.flush()  # announced again: the chat was off

    assert len(sent) == 2


def test_plugin_problems_from_the_store(frame: FakeFrame) -> None:
    ProblemStore().report(PluginRef(), "x")

    assert Notifier(frame, MagicMock(), host="f").problems() == {"plugin Calendar": "x"}


@dataclass(frozen=True)
class PluginRef:
    folder: str = "calendar"
    name: str = "Calendar"
