import logging
from datetime import datetime
from typing import Any
from unittest.mock import patch

import pytest

from epiframe.core import releases, updater
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.service.commands import (
    BUSY,
    NO_PREVIOUS,
    NOT_EPAPER,
    OK,
    UPDATING,
    Button,
    Command,
    Commands,
    InvalidArgument,
    MissingArgument,
    Refused,
    action_command,
    add_plugin_actions,
    positive,
    update,
)
from epiframe.service.frame import Care, Request, Trigger
from epiframe.web.extensions import Action, Level
from tests.epiframe.service.conftest import MakeFrame


def command(name: str, **fields: Any) -> Command:
    return Command(name, f"Run {name}", Level.CONTROL, lambda _: OK, **fields)


def test_commands_in_order() -> None:
    commands = Commands([command("b"), command("a")])

    assert [c.name for c in commands] == ["b", "a"]
    assert commands.get("a") is not None
    assert commands.get("c") is None


def test_name_taken() -> None:
    commands = Commands([command("next")])

    with pytest.raises(ValueError, match="'next' exists already"):
        commands.add(command("next"))


def test_surfaces() -> None:
    button = Button("B", "bi bi-b")
    commands = Commands(
        [
            command("everywhere", button=button),
            command("api", bot=False),
            command("bot", api=False),
        ]
    )

    assert [c.name for c in commands.for_api()] == ["everywhere", "api"]
    assert [c.name for c in commands.for_bot()] == ["everywhere", "bot"]
    assert [c.name for c in commands.buttons()] == ["everywhere"]


@pytest.mark.parametrize(("text", "value"), [("3", 3), (" 2 more", 2)])
def test_positive(text: str, value: int) -> None:
    assert positive(text) == value


@pytest.mark.parametrize("text", ["0", "-1", "x", "1.5"])
def test_positive_invalid(text: str) -> None:
    with pytest.raises(InvalidArgument, match="Invalid number") as error:
        positive(text)

    assert not isinstance(error.value, MissingArgument)
    assert isinstance(error.value, Refused)


def test_positive_missing() -> None:
    with pytest.raises(MissingArgument):
        positive("  ")


def test_levels_are_ordered() -> None:
    assert Level.VIEWER < Level.CONTROL < Level.ADMIN


def test_action_command() -> None:
    ran: list[str] = []
    action = Action("light", "Light On", lambda: ran.append("on"), "bi bi-lightbulb")

    result = action_command(action, "Lights")

    assert (result.name, result.description, result.plugin) == (
        "light",
        "Light On",
        "Lights",
    )
    assert result.button == Button("Light On", "bi bi-lightbulb")
    assert (result.level, result.api, result.bot) == (Level.CONTROL, True, True)
    assert result.run("") == OK
    assert ran == ["on"]


def test_action_command_description_and_level() -> None:
    action = Action(
        "lamp",
        "Lamp",
        lambda: None,
        "bi bi-lamp",
        description="Switch the lamp",
        level=Level.ADMIN,
    )

    result = action_command(action, "P")

    assert (result.description, result.level) == ("Switch the lamp", Level.ADMIN)


@pytest.mark.parametrize(
    ("name", "bot"),
    [
        ("light_2", True),
        ("x" * 32, True),
        ("x" * 33, False),
        ("light-off", False),
        ("LightOff", False),
    ],
)
def test_action_command_on_the_bot_with_a_telegram_name(name: str, bot: bool) -> None:
    action = Action(name, "Light", lambda: None, "bi bi-x")

    assert action_command(action, "P").bot is bot


def test_action_command_without_button() -> None:
    action = Action("hidden", "Hidden", lambda: None, "bi bi-x", button=False)

    assert action_command(action, "P").button is None


class FakePlugin:
    def __init__(self, name: str, *actions: Action, broken: bool = False) -> None:
        self.name = name
        self.actions = actions
        self.broken = broken
        self.frames: list[object] = []

    def add_action(self, frame: object) -> list[Action]:
        self.frames.append(frame)
        if self.broken:
            raise RuntimeError("bug")
        return list(self.actions)


def test_add_plugin_actions(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.ERROR)
    commands = Commands([command("next")])
    light = Action("light", "Light", lambda: None, "bi bi-lightbulb")
    taken = Action("next", "Not next", lambda: None, "bi bi-x")
    good = FakePlugin("Good", light)
    plugins = [good, FakePlugin("Broken", broken=True), FakePlugin("Taker", taken)]
    frame = object()

    add_plugin_actions(commands, plugins, frame)  # type: ignore[arg-type]

    assert [c.name for c in commands] == ["next", "light"]
    assert commands.get("next").description == "Run next"  # type: ignore[union-attr]
    assert good.frames == [frame]
    assert "Plugin Broken failed to add its actions" in caplog.text
    assert "Plugin Taker failed to add its actions" in caplog.text


# ------------------------------------------------------------ care for the panel


@pytest.mark.parametrize(
    ("name", "care"), [("clean", Care.CLEAN), ("storage", Care.STORAGE)]
)
def test_care(
    name: str, care: Care, make_frame: MakeFrame, triggers: list[Request]
) -> None:
    frame = make_frame()
    found = frame.commands.get(name)
    assert found is not None

    assert found.run("") == OK

    assert triggers == [care]
    assert found in frame.commands.buttons()


@pytest.mark.parametrize("name", ["clean", "storage"])
def test_care_only_for_epaper(
    name: str, make_frame: MakeFrame, triggers: list[Request]
) -> None:
    frame = make_frame(display_type="HDMI")
    found = frame.commands.get(name)
    assert found is not None

    with pytest.raises(Refused, match=NOT_EPAPER):
        found.run("")

    assert triggers == []
    assert found not in frame.commands.buttons()


def test_no_cleaning_during_a_photo_change(make_frame: MakeFrame) -> None:
    frame = make_frame()
    found = frame.commands.get("clean")
    assert found is not None

    with frame.changing(), pytest.raises(Refused, match=BUSY):
        found.run("")


# -------------------------------------------------------------------- previous


def test_previous_photo(make_frame: MakeFrame, triggers: list[Request]) -> None:
    frame = make_frame()
    previous = frame.commands.get("previous")
    assert previous is not None
    with pytest.raises(Refused, match=NO_PREVIOUS):  # no index yet
        previous.run("")
    first, second = (Photo(name, "Local", datetime(2024, 5, 1)) for name in "ab")
    with PhotoIndex(frame.config.get("photo_db_file")) as index:
        index.replace_source("Local", [first, second])
        index.add_history(first)
        with pytest.raises(Refused, match=NO_PREVIOUS):  # only the photo on it
            previous.run("")
        index.add_history(second)
        index.set_on_frame(second)

    assert previous.run("") == OK

    assert triggers == [Trigger.PREVIOUS]
    assert previous in frame.commands.buttons()
    with frame.changing(), pytest.raises(Refused, match=BUSY):
        previous.run("")


# ------------------------------------------------------------------------ hold


def test_hold_and_resume(make_frame: MakeFrame) -> None:
    frame = make_frame()
    hold, resume = frame.commands.get("hold"), frame.commands.get("resume")
    assert hold
    assert resume

    states = [frame.held]
    assert hold.run("") == "OK\nThe photo stays until it is resumed"
    states.append(frame.held)
    assert resume.run("") == OK
    states.append(frame.held)
    assert hold.run("2h").startswith("OK\nThe photo stays until 20")
    assert [*states, frame.held] == [False, True, False, True]


def test_hold_switch(make_frame: MakeFrame) -> None:
    frame = make_frame()
    hold = frame.commands.get("hold")
    assert hold

    for argument, held in (
        ("on", True),
        ("off", False),
        ("toggle", True),
        ("toggle", False),
    ):
        hold.run(argument)
        assert frame.held is held


@pytest.mark.parametrize("argument", ["2", "soon"])
def test_wrong_hold(make_frame: MakeFrame, argument: str) -> None:
    hold = make_frame().commands.get("hold")
    assert hold

    with pytest.raises(InvalidArgument, match=r"Use e\.g\. /hold 2h"):
        hold.run(argument)


# ------------------------------------------------------------------ the update


@pytest.fixture
def release(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epiframe.core.releases.new_release",
        lambda: releases.Release("v9.0.0", "https://example.org"),
    )


def test_update(release: None) -> None:
    with (
        patch("epiframe.core.updater.running", return_value=False),
        patch("epiframe.core.updater.start", return_value=True) as start,
    ):
        answer = update("")

    start.assert_called_once_with()
    assert answer.startswith("Updating to v9.0.0: the frame stops")
    started = updater.started()
    assert started is not None
    assert started.tag == "v9.0.0"


def test_update_without_a_release() -> None:
    with pytest.raises(Refused, match="No newer ePiframe release"):
        update("")


def test_update_twice(release: None) -> None:
    with (
        patch("epiframe.core.updater.running", return_value=True),
        pytest.raises(Refused, match=UPDATING),
    ):
        update("")


def test_update_does_not_start(release: None) -> None:
    with (
        patch("epiframe.core.updater.running", return_value=False),
        patch("epiframe.core.updater.start", return_value=False),
        pytest.raises(Refused, match="can't start"),
    ):
        update("")

    assert not updater.in_progress()


@pytest.mark.parametrize("installed", [True, False])
def test_update_command(make_frame: MakeFrame, installed: bool) -> None:
    command = make_frame().commands.get("update")
    assert command is not None

    with patch("epiframe.core.updater.installed", return_value=installed):
        assert command.available() is installed
    assert command.level == Level.ADMIN
    assert command.button is not None
    assert not command.button.tools  # with the release on the Tools page
