from datetime import datetime, timedelta
from pathlib import Path

import pytest

from epiframe.service.commands import InvalidArgument
from epiframe.service.temporary_commands import is_time
from epiframe.service.upload_commands import queue, upload_answer, upload_commands
from epiframe.uploads.queue import Added, Options
from tests.epiframe.bot.conftest import FakeConfig, FakeFrame

NOON = datetime(2026, 12, 26, 12, 0).astimezone()


@pytest.fixture
def frame(tmp_path: Path) -> FakeFrame:
    return FakeFrame(tmp_path)


@pytest.mark.parametrize(
    ("added", "awake", "triggers", "answer"),
    [
        (Added(1, True), True, False, "Sending photo to display"),
        (Added(1, True), False, True, "Sending photo to display"),
        (Added(1, True), False, False, "Off hours: it is shown when the frame wakes"),
        (
            Added(3, False),
            True,
            True,
            "In the queue: number 3 (/next shows the next one now)",
        ),
    ],
)
def test_upload_answer(
    frame: FakeFrame, added: Added, awake: bool, triggers: bool, answer: str
) -> None:
    frame.awake, frame.triggers_enabled = awake, triggers

    assert upload_answer(frame, added, Options()) == answer


def test_upload_answer_not_kept(frame: FakeFrame) -> None:
    frame.config = FakeConfig(use_local="0")

    answer = upload_answer(frame, Added(1, True), Options(keep=True))

    assert answer == (
        "Sending photo to display\nNot kept in the library: the local source is off"
    )


def test_queue_empty(frame: FakeFrame) -> None:
    assert queue(frame, "") == "No uploaded photos wait"


def test_queue_waiting_and_on_frame(frame: FakeFrame) -> None:
    frame.uploads.add(b"1", "jpg", Options("2h"))
    frame.uploads.take(NOON)
    frame.uploads.add(b"2", "jpg", Options())
    frame.uploads.add(b"3", "jpg", Options())
    end = (NOON + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")

    assert queue(frame, "") == (
        f"Uploaded photos waiting: 2\nThe uploaded photo on the frame until {end}"
    )


def test_queue_clear(frame: FakeFrame) -> None:
    frame.uploads.add(b"1", "jpg", Options())

    assert queue(frame, " Clear ") == "Dropped the waiting uploaded photos: 1"
    assert frame.uploads.waiting() == []


def test_queue_wrong_argument(frame: FakeFrame) -> None:
    with pytest.raises(InvalidArgument, match="Expected nothing or clear"):
        queue(frame, "all")


def test_queue_command(frame: FakeFrame) -> None:
    (command,) = upload_commands(frame)

    assert command.name == "queue"
    assert command.run("") == "No uploaded photos wait"


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("2h", True),
        ("30m", True),
        ("18:00", True),
        ("tomorrow", False),
        ("Beach", False),
    ],
)
def test_is_time(word: str, expected: bool) -> None:
    assert is_time(word) is expected
