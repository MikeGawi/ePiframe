import logging
from typing import Any

import pytest

from epiframe.service.commands import (
    OK,
    Button,
    Command,
    Commands,
    InvalidArgument,
    MissingArgument,
    Refused,
    action_command,
    add_plugin_actions,
    positive,
)
from epiframe.web.extensions import Action, Level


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
