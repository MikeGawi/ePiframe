import logging
from pathlib import Path

import pytest

from epiframe.bot import commands as bot
from epiframe.bot.commands import COMMANDS, Command, Commands, help_text, parse
from epiframe.service.commands import BUSY
from epiframe.service.commands import Command as FrameCommand
from epiframe.stats.store import MetricsStore
from epiframe.web.extensions import Level
from tests.epiframe.bot.conftest import FakeChat, FakeFrame

HELP = """\
*ePiframe (e-Paper Raspberry Pi Photo Frame) Telegram bot*

Commands:
/start - Show help
/help - Show help
/ping - Ping frame
/echo # - Say # text
/status - Show frame status
/when - Show next update time
/current - Show current photo
/original - Show current original photo
/stats # - Show statistics charts (# = day, week, month or year)
/log # - Show the last lines of the log (# = how many)
/next - Show the next photo
/previous - Show the photo shown before (again: one further back)
/longer # - Show the current photo # times longer
/hold # - Keep the current photo (# = 2h, 18:00, tomorrow; without: until resumed)
/resume - Change the photos again after a hold
/display # - Turn the HDMI display on or off (# = on/off/toggle), show its state
/clean - Clean the e-Paper display (black, white, the photo again)
/restart - Restart the ePiframe service
/reboot - Reboot the frame
/update - Update ePiframe to the newest release (it goes back when that fails)
/poweroff - Power off the frame
/storage - Clear the e-Paper display to white and power off (to store the frame)

The photo of /current and /original comes with buttons: Next, Longer and Original
Upload photo to display it on frame"""


def run(commands: Commands, text: str) -> list[tuple[str, object]]:
    chat = FakeChat()
    commands.run(text, chat)
    return chat.sent


def test_command_usage() -> None:
    assert Command("ping", "Ping frame").usage == "/ping"
    assert Command("echo", "Say # text", argument=True).usage == "/echo #"


def test_commands_have_handlers(commands: Commands) -> None:
    assert [command.name for command in COMMANDS] == list(commands.handlers)


def test_help_text(commands: Commands) -> None:
    assert help_text(commands.menu()) == HELP


def test_menu_has_the_frame_commands_for_the_bot(commands: Commands) -> None:
    names = [command.name for command in commands.menu()]

    assert names[len(COMMANDS) :] == [
        "next",
        "previous",
        "longer",
        "hold",
        "resume",
        "display",
        "clean",
        "restart",
        "reboot",
        "update",
        "poweroff",
        "storage",
    ]


def test_frame_command_not_for_the_bot(commands: Commands, frame: FakeFrame) -> None:
    frame.commands.add(
        FrameCommand("apionly", "API only", Level.CONTROL, lambda _: "ran", bot=False)
    )

    assert run(commands, "/apionly") == [("text", "Unsupported command")]
    assert "apionly" not in [command.name for command in commands.menu()]


@pytest.mark.parametrize(
    ("text", "call"),
    [("/restart", "restart"), ("/poweroff", "power_off"), ("/storage", "store")],
)
def test_stopping_commands_answer_first(
    commands: Commands, frame: FakeFrame, text: str, call: str
) -> None:
    chat = FakeChat()
    frame.calls.append(("before",))

    commands.run(text, chat)

    assert chat.sent == [("text", "OK")]
    assert frame.calls == [("before",), (call,)]


@pytest.mark.parametrize(
    ("text", "on"), [("/display on", True), ("/display OFF", False)]
)
def test_display_power(
    commands: Commands, frame: FakeFrame, text: str, on: bool
) -> None:
    assert run(commands, text) == [("text", "OK")]
    assert frame.calls == [("display", on)]


@pytest.mark.parametrize(
    ("state", "text"),
    [(True, "on"), (False, "off or unknown"), (None, "off or unknown")],
)
def test_display_state(
    commands: Commands, frame: FakeFrame, state: bool | None, text: str
) -> None:
    frame.hdmi.on = state

    assert run(commands, "/display") == [("text", f"HDMI display: {text}")]
    assert frame.calls == []


def test_display_wrong_word(commands: Commands, frame: FakeFrame) -> None:
    assert run(commands, "/display dim") == [
        ("text", "Wrong power 'dim', expected on, off or toggle")
    ]
    assert frame.calls == []


def test_frame_command_cannot_shadow_the_bot_ones(
    commands: Commands, frame: FakeFrame
) -> None:
    frame.commands.add(
        FrameCommand("status", "Not the status", Level.CONTROL, lambda _: "taken")
    )

    assert [c.name for c in commands.menu()].count("status") == 1
    assert str(run(commands, "/status")[0][1]).startswith("State: ")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("/ping", ("ping", "")),
        ("  /Ping  ", ("ping", "")),
        ("/echo hello  world ", ("echo", "hello  world")),
        ("/echo\nhello", ("echo", "hello")),
        ("/echo@ePiframeBot a@b c", ("echo", "a@b c")),
        ("/longer@ePiframeBot 2", ("longer", "2")),
        ("hello there", ("", "there")),
        ("", ("", "")),
    ],
)
def test_parse(text: str, expected: tuple[str, str]) -> None:
    assert parse(text) == expected


@pytest.mark.parametrize("text", ["/start", "/help", "/HELP@bot"])
def test_help(commands: Commands, text: str) -> None:
    assert run(commands, text) == [("markdown", HELP)]


def test_ping(commands: Commands) -> None:
    assert run(commands, "/ping") == [("text", "Pong")]


def test_echo(commands: Commands) -> None:
    # plain text: Markdown characters are sent as they are
    assert run(commands, "/echo snake_case *bold") == [("text", "snake_case *bold")]


def test_echo_without_text(commands: Commands) -> None:
    assert run(commands, "/echo") == [("text", "What to say? /echo #")]


@pytest.mark.parametrize("text", ["/unknown", "hello", ""])
def test_unknown(commands: Commands, text: str) -> None:
    assert run(commands, text) == [("text", "Unsupported command")]


def test_reboot(commands: Commands, frame: FakeFrame) -> None:
    chat = FakeChat()
    frame.calls.append(("before",))

    commands.run("/reboot", chat)

    assert chat.sent == [("text", "OK")]
    assert frame.calls == [("before",), ("reboot",)]


def test_when(commands: Commands) -> None:
    assert run(commands, "/when") == [
        ("text", "Next update:\nat 12:00:00\nin 5 mins 0 secs")
    ]


def test_next(commands: Commands, frame: FakeFrame) -> None:
    assert run(commands, "/next") == [("text", "OK")]
    assert frame.calls == [("next_photo",)]


def test_next_busy(commands: Commands, frame: FakeFrame) -> None:
    frame.busy = True

    assert run(commands, "/next") == [("text", BUSY)]
    assert frame.calls == []


def test_current(commands: Commands, frame: FakeFrame) -> None:
    frame.current = Path("/frame/photo.bmp")
    frame.caption = "Beach\n1 July 2019\nGoogle Drive"
    chat = FakeChat()

    commands.run("/current", chat)

    assert chat.sent == [("photo", Path("/frame/photo.bmp"))]
    assert chat.caption == "Beach\n1 July 2019\nGoogle Drive"
    assert [button.data for button in chat.buttons] == [
        "previous",
        "next",
        "longer 2",
        "original",
    ]


def test_original(commands: Commands, frame: FakeFrame) -> None:
    frame.original = Path("/frame/origphoto.jpg")
    chat = FakeChat()

    commands.run("/original", chat)

    assert chat.sent == [("photo", Path("/frame/origphoto.jpg"))]
    assert [button.data for button in chat.buttons] == [
        "previous",
        "next",
        "longer 2",
        "current",
    ]
    assert [button.text for button in chat.buttons] == [
        "\N{BLACK LEFT-POINTING DOUBLE TRIANGLE WITH VERTICAL BAR} Previous",
        "\N{BLACK RIGHT-POINTING DOUBLE TRIANGLE WITH VERTICAL BAR} Next",
        "\N{HOURGLASS WITH FLOWING SAND} Longer \N{MULTIPLICATION SIGN}2",
        "\N{FRAME WITH PICTURE} Current",
    ]


@pytest.mark.parametrize("text", ["/current", "/original"])
def test_photo_missing(commands: Commands, text: str) -> None:
    assert run(commands, text) == [("text", "Error")]


def test_longer(commands: Commands, frame: FakeFrame) -> None:
    assert run(commands, "/longer 2 and more") == [
        ("text", "OK\nWill be displayed 2 time(s) longer (5 is max in configuration)")
    ]
    assert frame.calls == [("save_multiplier", 2)]


def test_longer_sums_up(commands: Commands, frame: FakeFrame) -> None:
    frame.multiplier.value = 2

    assert run(commands, "/longer 1") == [
        (
            "text",
            "OK\nWill be displayed 3 time(s) longer (5 is max in configuration)"
            "\nMultiplication sum up if already set",
        )
    ]
    assert frame.calls == [("save_multiplier", 3)]


def test_longer_is_capped(commands: Commands, frame: FakeFrame) -> None:
    frame.multiplier.value = 4

    run(commands, "/longer 7")

    assert frame.calls == [("save_multiplier", 5)]


def test_longer_negative_interval_ignored(commands: Commands, frame: FakeFrame) -> None:
    frame.multiplier.value = -1

    run(commands, "/longer 1")

    assert frame.calls == [("save_multiplier", 1)]


@pytest.mark.parametrize("value", ["0", "-1", "x", "1.5"])
def test_longer_invalid(commands: Commands, frame: FakeFrame, value: str) -> None:
    assert run(commands, f"/longer {value}") == [("text", "Invalid number")]
    assert frame.calls == []


def test_longer_without_value(commands: Commands) -> None:
    assert run(commands, "/longer") == [("text", "How many times longer? /longer #")]


def test_longer_disabled(commands: Commands, frame: FakeFrame) -> None:
    frame.interval_enabled = False

    assert run(commands, "/longer 2") == [
        ("text", "Interval multiplication is disabled in configuration")
    ]
    assert frame.calls == []


def write_system(tmp_path: Path) -> None:
    (tmp_path / "meminfo").write_text(
        "MemTotal: 3906250 kB\nMemAvailable: 2929688 kB\n"
        "SwapTotal: 102400 kB\nSwapFree: 102400 kB\n"
    )
    (tmp_path / "uptime").write_text("273906.75 1009238.48\n")
    (tmp_path / "loadavg").write_text("0.5 0.25 0.125 1/389 12345\n")
    (tmp_path / "temp").write_text("48300\n")


def test_status(commands: Commands, tmp_path: Path) -> None:
    write_system(tmp_path)

    assert run(commands, "/status") == [
        (
            "text",
            "State: Idle\n"
            "Memory: 1000 / 4000 MB used (25 %)\n"
            "Swap: 0 / 105 MB used (0 %)\n"
            "Uptime: 3 days, 4:05:06\n"
            "Load: 0.50 0.25 0.12\n"
            "Temperature: 48.3 \N{DEGREE SIGN}C",
        )
    ]


def test_status_fahrenheit(
    commands: Commands, frame: FakeFrame, tmp_path: Path
) -> None:
    (tmp_path / "temp").write_text("50000\n")
    frame.metric = False

    assert run(commands, "/status") == [
        ("text", "State: Idle\nTemperature: 122.0 \N{DEGREE SIGN}F")
    ]


def test_status_busy(commands: Commands, frame: FakeFrame) -> None:
    frame.busy = True

    assert run(commands, "/status") == [("text", "State: Busy (changing the photo)")]


def test_status_nothing_else_available(commands: Commands) -> None:
    assert run(commands, "/status") == [("text", "State: Idle")]


def test_status_lines_default_paths() -> None:
    commands = Commands(FakeFrame(Path()))

    assert commands.proc == Path("/proc")
    assert commands.thermal == Path("/sys/class/thermal/thermal_zone0/temp")


def test_not_allowed_message() -> None:
    assert bot.NOT_ALLOWED_REP.format(42) == (
        "This chat is not allowed to control the frame.\n"
        "Add its id 42 to chat_id in the [Telegram bot] section of the configuration."
    )


# ---------------------------------------------------------------- buttons


def test_press_next(
    commands: Commands, frame: FakeFrame, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")
    chat = FakeChat()

    answer = commands.press("next", chat)

    assert (answer, chat.sent) == ("OK", [])
    assert frame.calls == [("next_photo",)]
    assert "Telegram chat 7 (Bob): command next" in caplog.messages


def test_press_next_busy(commands: Commands, frame: FakeFrame) -> None:
    frame.busy = True

    assert commands.press("next", FakeChat()) == BUSY


def test_press_longer(commands: Commands, frame: FakeFrame) -> None:
    answer = commands.press("longer 2", FakeChat())

    assert "Will be displayed 2 time(s) longer" in answer
    assert ("save_multiplier", 2) in frame.calls


def test_press_original(commands: Commands, frame: FakeFrame) -> None:
    frame.original = Path("/frame/origphoto.jpg")
    chat = FakeChat()

    assert commands.press("original", chat) == ""
    assert chat.sent == [("photo", Path("/frame/origphoto.jpg"))]


@pytest.mark.parametrize("data", ["what", "restart", "", "ping"])
def test_press_unknown(commands: Commands, frame: FakeFrame, data: str) -> None:
    # restart stops the service: never from a button; the bot's own commands
    # other than the photos have no buttons
    assert commands.press(data, FakeChat()) == "Unsupported command"
    assert frame.calls == []


# ------------------------------------------------------------------ stats


def test_stats(commands: Commands, frame: FakeFrame) -> None:
    MetricsStore(frame.stats_file).add({"cpu": 7.0, "load1": 0.31})
    chat = FakeChat()

    commands.run("/stats", chat)

    assert chat.sent == [
        ("image", "Last 24 h \N{MIDDLE DOT} CPU 7 % \N{MIDDLE DOT} load 0.31")
    ]
    assert chat.image.startswith(b"\x89PNG")


def test_stats_of_a_period(commands: Commands) -> None:
    assert run(commands, "/stats Week") == [("image", "Last week")]


def test_stats_wrong_period(commands: Commands) -> None:
    assert run(commands, "/stats decade") == [
        ("text", "Use /stats day, week, month or year")
    ]


def test_stats_off(commands: Commands, frame: FakeFrame) -> None:
    frame.stats_enabled = False

    assert run(commands, "/stats") == [
        (
            "text",
            "Statistics are off: turn on show_stats in the [Web interface] section",
        )
    ]


# -------------------------------------------------------------------- log


def write_log(frame: FakeFrame, count: int, width: int = 10) -> None:
    lines = (f"{number:0{width}d}" for number in range(count))
    frame.log_file.write_text("\n".join(lines) + "\n")


def log_text(commands: Commands, line: str) -> str:
    ((_kind, text),) = run(commands, line)
    assert isinstance(text, str)
    return text


def test_log(commands: Commands, frame: FakeFrame) -> None:
    write_log(frame, 30)

    assert run(commands, "/log")[0][0] == "markdown"
    lines = log_text(commands, "/log").splitlines()
    assert (lines[0], lines[-1]) == ("```", "```")
    assert lines[1:-1] == [f"{number:010d}" for number in range(10, 30)]


def test_log_with_a_number(commands: Commands, frame: FakeFrame) -> None:
    write_log(frame, 30)

    assert log_text(commands, "/log 3").splitlines()[1:-1] == [
        "0000000027",
        "0000000028",
        "0000000029",
    ]


def test_log_fits_a_message(commands: Commands, frame: FakeFrame) -> None:
    write_log(frame, 5000, width=100)  # bigger than the part read from the end

    text = log_text(commands, "/log 1000")

    assert len(text) <= bot.MESSAGE_LIMIT
    lines = text.splitlines()[1:-1]
    assert lines[-1] == f"{4999:0100d}"
    assert all(len(line) == 100 for line in lines)  # no cut line


def test_log_hides_code_fences(commands: Commands, frame: FakeFrame) -> None:
    frame.log_file.write_text("before\n```oops```\n")

    ((_kind, text),) = run(commands, "/log")

    assert text == "```\nbefore\n` ` `oops` ` `\n```"


def test_log_of_too_long_lines(commands: Commands, frame: FakeFrame) -> None:
    frame.log_file.write_text("x" * 5000 + "\n")

    assert run(commands, "/log") == [("markdown", "The log is empty")]


@pytest.mark.parametrize("content", [None, ""])
def test_log_empty(commands: Commands, frame: FakeFrame, content: str | None) -> None:
    if content is not None:
        frame.log_file.write_text(content)

    assert run(commands, "/log") == [("markdown", "The log is empty")]


def test_log_invalid_number(commands: Commands) -> None:
    assert run(commands, "/log many") == [("text", "Invalid number")]
