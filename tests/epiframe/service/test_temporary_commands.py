import re
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from epiframe.service import temporary_commands as module
from epiframe.service.commands import InvalidArgument, MissingArgument, Refused
from epiframe.service.temporary_commands import (
    BAD_TIME,
    LAYOUT_WORD,
    NOTHING,
    OFF_HOURS,
    TOO_LONG,
    layout_of,
    split_time,
    temporary_commands,
    until_of,
)
from epiframe.temporary.download import DownloadError
from epiframe.temporary.model import Content, Kind, Layout
from epiframe.web.extensions import Level

NOW = datetime(2026, 12, 15, 17, 0).astimezone()


class Config:
    def __init__(self) -> None:
        self.values = {
            "message_minutes": "60",
            "image_minutes": "5",
            "message_layout": "screen",
        }

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


class Frame:
    def __init__(self, folder: Path, *, working: bool = True) -> None:
        self.config = Config()
        self.folder = folder
        self.is_working = working
        self.triggers_enabled = False
        self.shown: list[Content] = []

    def working(self, now: datetime | None = None) -> bool:
        return self.is_working

    def path(self, name: str) -> Path:
        return self.folder / name

    def show_temporary(self, content: Content) -> None:
        self.shown.append(content)


@pytest.fixture(autouse=True)
def now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "_now", lambda: NOW)


@pytest.fixture
def frame(tmp_path: Path) -> Frame:
    return Frame(tmp_path)


def run(frame: Frame, name: str, argument: str) -> str:
    commands = {command.name: command for command in temporary_commands(frame)}
    return commands[name].run(argument)


# ---------------------------------------------------------------------- time


@pytest.mark.parametrize(
    ("argument", "until", "rest"),
    [
        ("Dinner is ready", None, "Dinner is ready"),
        ("30m Dinner is ready", NOW + timedelta(minutes=30), "Dinner is ready"),
        ("2h  Dinner", NOW + timedelta(hours=2), "Dinner"),
        ("18:30 Dentist", NOW.replace(hour=18, minute=30), "Dentist"),
        ("tomorrow we go", None, "tomorrow we go"),
        ("7 dwarfs", None, "7 dwarfs"),
        ("25:99 what", None, "25:99 what"),
        ("30m", None, "30m"),  # nothing to show without it
        ("  ", None, ""),
    ],
)
def test_split_time(argument: str, until: datetime | None, rest: str) -> None:
    assert split_time(argument, NOW) == (until, rest)


def test_until_of() -> None:
    assert until_of("", NOW) is None
    assert until_of(" 2h ", NOW) == NOW + timedelta(hours=2)
    with pytest.raises(InvalidArgument, match=BAD_TIME.format("soon")):
        until_of("soon", NOW)


def test_layout_of() -> None:
    assert layout_of("") is None
    assert layout_of(" Strip ") is Layout.STRIP
    with pytest.raises(InvalidArgument, match=LAYOUT_WORD.format("box")):
        layout_of("box")


# ------------------------------------------------------------------- message


def test_message(frame: Frame) -> None:
    answer = run(frame, "message", "Dinner is ready")

    assert answer == "OK\nShown until 2026-12-15 18:00"
    until = NOW + timedelta(hours=1)
    assert frame.shown == [Content(Kind.MESSAGE, until, "Dinner is ready")]


def test_message_with_its_time_and_layout(frame: Frame) -> None:
    frame.config.values["message_layout"] = "strip"

    run(frame, "message", "30m Dinner")

    until = NOW + timedelta(minutes=30)
    assert frame.shown == [Content(Kind.MESSAGE, until, "Dinner", Layout.STRIP)]


def test_message_of_the_api(frame: Frame) -> None:
    until = NOW + timedelta(hours=3)

    module.show_message(frame, " Dinner ", until, Layout.STRIP)

    assert frame.shown == [Content(Kind.MESSAGE, until, "Dinner", Layout.STRIP)]


@pytest.mark.parametrize(
    ("argument", "error", "text"),
    [
        ("", MissingArgument, ""),
        ("x" * 201, InvalidArgument, TOO_LONG),
        ("🍲 🎉", InvalidArgument, NOTHING),
    ],
)
def test_wrong_message(
    frame: Frame, argument: str, error: type[Refused], text: str
) -> None:
    with pytest.raises(error) as refused:
        run(frame, "message", argument)

    assert refused.value.message == text
    assert frame.shown == []


def test_off_hours(frame: Frame) -> None:
    frame.is_working = False

    with pytest.raises(Refused, match=re.escape(OFF_HOURS)):
        run(frame, "message", "Dinner")

    frame.triggers_enabled = True
    run(frame, "message", "Dinner")
    assert len(frame.shown) == 1


# --------------------------------------------------------------------- image


@pytest.fixture
def download(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> MagicMock:
    mock = MagicMock(return_value=tmp_path / "temporary_original.jpg")
    monkeypatch.setattr(module, "download_image", mock)
    return mock


def test_image(frame: Frame, download: MagicMock, tmp_path: Path) -> None:
    answer = run(frame, "image", "2m http://ha.local/local/door.jpg")

    assert answer == "OK\nShown until 2026-12-15 17:02"
    download.assert_called_once_with("http://ha.local/local/door.jpg", tmp_path)
    file = str(tmp_path / "temporary_original.jpg")
    until = NOW + timedelta(minutes=2)
    assert frame.shown == [Content(Kind.IMAGE, until, image=file)]


def test_image_for_its_default_time(frame: Frame, download: MagicMock) -> None:
    run(frame, "image", "http://ha.local/local/door.jpg")

    assert frame.shown[0].until == NOW + timedelta(minutes=5)


def test_image_that_cant_be_downloaded(frame: Frame, download: MagicMock) -> None:
    download.side_effect = DownloadError("Not an image: boom")

    with pytest.raises(InvalidArgument, match="Not an image: boom"):
        run(frame, "image", "http://ha.local/x")
    assert frame.shown == []


def test_image_needs_an_address(frame: Frame, download: MagicMock) -> None:
    with pytest.raises(MissingArgument):
        run(frame, "image", " ")
    download.assert_not_called()


def test_image_off_hours(frame: Frame, download: MagicMock) -> None:
    frame.is_working = False

    with pytest.raises(Refused, match=re.escape(OFF_HOURS)):
        run(frame, "image", "http://ha.local/x")
    download.assert_not_called()


def test_commands(frame: Frame) -> None:
    message, image = temporary_commands(frame)

    assert (message.name, message.level, message.bot, message.api) == (
        "message",
        Level.CONTROL,
        True,
        True,
    )
    assert message.argument is not None
    assert message.argument.text
    assert message.button is not None
    assert image.name == "image"
    assert image.button is None
