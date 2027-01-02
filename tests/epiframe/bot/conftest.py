from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from telebot.types import Message

from epiframe.bot.commands import Button, Commands
from epiframe.service import commands as frame_commands
from epiframe.uploads.queue import Added, Options, UploadQueue


def message(chat_id: int = 1, **fields: Any) -> Message:
    data = {"message_id": 1, "date": 0, "chat": {"id": chat_id, "type": "private"}}
    parsed: Message = Message.de_json(data | fields)  # type: ignore[no-untyped-call]
    return parsed


class FakeMultiplier:
    """:class:`epiframe.service.commands.Multiplier` recording saves in ``calls``."""

    def __init__(self, calls: list[tuple[Any, ...]]) -> None:
        self.calls = calls
        self.value = 0

    def read(self) -> int:
        return self.value

    def save(self, multiplier: int) -> None:
        self.calls.append(("save_multiplier", multiplier))


class FakeHdmi:
    """:class:`epiframe.service.commands.Display` recording in ``calls``."""

    def __init__(self, calls: list[tuple[Any, ...]]) -> None:
        self.calls = calls
        self.on: bool | None = None

    def set(self, on: bool) -> None:
        self.calls.append(("display", on))

    def state(self) -> bool | None:
        return self.on


class FakeConfig:
    def __init__(self, **values: str) -> None:
        self.values = {"use_local": "1", "language": "en"} | values

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


class FakeFrame:
    """:class:`epiframe.bot.commands.Frame` recording the actions in ``calls``."""

    def __init__(self, tmp_path: Path) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.token = "123456:SECRET-token"  # noqa: S105 (fake)
        self.chat_id = "1,-2"
        self.busy = False
        self.epaper = True
        self.held = False
        self.metric = True
        self.interval_enabled = True
        self.max_interval = 5
        self.multiplier = FakeMultiplier(self.calls)
        self.hdmi = FakeHdmi(self.calls)
        self.download = tmp_path / "photo"
        self.current: Path | None = None
        self.original: Path | None = None
        self.commands = frame_commands.Commands(frame_commands.frame_commands(self))
        self.stats_enabled = True
        self.stats_file = tmp_path / "stats.db"
        self.log_file = tmp_path / "ePiframe.log"
        self.config = FakeConfig()
        self.uploads = UploadQueue(tmp_path / "uploads")
        self.triggers_enabled = True
        self.awake = True
        self.caption = ""

    def working(self, now: datetime | None = None) -> bool:
        return self.awake

    def upload(
        self,
        content: bytes,
        extension: str,
        options: Options,
        *,
        sender: str = "",
        group: str = "",
    ) -> Added:
        self.calls.append(("upload", content, extension, options, sender, group))
        return self.uploads.add(content, extension, options, sender, group)

    def photo_caption(self) -> str:
        return self.caption

    def refresh(self) -> None:
        self.calls.append(("refresh",))

    def next_photo(self) -> None:
        self.calls.append(("next_photo",))

    def previous_photo(self) -> None:
        self.calls.append(("previous_photo",))

    @property
    def has_previous(self) -> bool:
        return True

    def redisplay(self) -> None:
        self.calls.append(("redisplay",))

    def hold(self, until: datetime) -> None:
        self.calls.append(("hold", until))

    def release(self) -> None:
        self.calls.append(("release",))

    def clean(self) -> None:
        self.calls.append(("clean",))

    def store(self) -> None:
        self.calls.append(("store",))

    def download_file(self, extension: str) -> Path:
        return Path(f"{self.download}.{extension}")

    def current_file(self) -> Path | None:
        return self.current

    def original_file(self) -> Path | None:
        return self.original

    def next_update_text(self) -> str:
        return "at 12:00:00\nin 5 mins 0 secs"

    def reboot(self) -> None:
        self.calls.append(("reboot",))

    def restart(self) -> None:
        self.calls.append(("restart",))

    def power_off(self) -> None:
        self.calls.append(("power_off",))


class FakeChat:
    """:class:`epiframe.bot.commands.Chat` recording what was sent."""

    who = "Telegram chat 7 (Bob)"

    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []
        self.buttons: list[Button] = []
        self.caption = ""
        self.image = b""

    def send_text(self, text: str, markdown: bool = False) -> None:
        self.sent.append(("markdown" if markdown else "text", text))

    def send_photo(
        self, path: Path, buttons: Sequence[Button] = (), caption: str = ""
    ) -> None:
        self.sent.append(("photo", path))
        self.buttons = list(buttons)
        self.caption = caption

    def send_image(self, data: bytes, caption: str) -> None:
        self.sent.append(("image", caption))
        self.image = data


@pytest.fixture
def frame(tmp_path: Path) -> FakeFrame:
    return FakeFrame(tmp_path)


@pytest.fixture
def chat() -> FakeChat:
    return FakeChat()


@pytest.fixture
def commands(frame: FakeFrame, tmp_path: Path) -> Commands:
    # an empty /proc and no thermal file unless a test writes them
    return Commands(frame, proc=tmp_path, thermal=tmp_path / "temp")
