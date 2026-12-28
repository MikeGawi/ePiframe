import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from epiframe.uploads.queue import (
    STATE_NAME,
    Added,
    Options,
    Upload,
    UploadQueue,
    options_of,
)

NOW = datetime(2026, 12, 26, 10, 0).astimezone()


@pytest.fixture
def queue(tmp_path: Path) -> UploadQueue:
    return UploadQueue(tmp_path / "uploads")


def files(queue: UploadQueue) -> list[str]:
    return sorted(path.name for path in queue.folder.glob("upload-*"))


def test_first_upload_is_shown_at_once(queue: UploadQueue) -> None:
    added = queue.add(b"JPEG", "JPG", Options(), "Bob")

    assert added == Added(1, at_once=True)
    (upload,) = queue.waiting()
    assert upload.sender == "Bob"
    assert upload.file.endswith(".jpg")
    assert queue.path(upload).read_bytes() == b"JPEG"


def test_uploads_wait_one_after_another(queue: UploadQueue) -> None:
    queue.add(b"1", "jpg", Options())
    queue.take(NOW)  # on the frame

    assert queue.add(b"2", "jpg", Options()) == Added(1, at_once=False)
    assert queue.add(b"3", "jpg", Options()) == Added(2, at_once=False)


def test_take_in_order_and_remove_the_one_before(queue: UploadQueue) -> None:
    queue.add(b"1", "jpg", Options())
    queue.add(b"2", "png", Options("2h"))

    first = queue.take(NOW)
    second = queue.take(NOW)

    assert first is not None
    assert second is not None
    assert queue.path(second).read_bytes() == b"2"
    assert not queue.path(first).exists()  # replaced on the frame
    assert queue.shown() == second
    assert queue.shown_until() == NOW + timedelta(hours=2)
    assert queue.take(NOW) is None  # nothing waits: the upload stays shown
    assert queue.shown() == second


def test_usual_time(queue: UploadQueue) -> None:
    queue.add(b"1", "jpg", Options())

    queue.take(NOW)

    assert queue.shown_until() is None


def test_wrong_time_is_the_usual_time(
    queue: UploadQueue, caplog: pytest.LogCaptureFixture
) -> None:
    queue.add(b"1", "jpg", Options("soon"))

    upload = queue.take(NOW)

    assert upload is not None
    assert upload.until is None
    assert "Not a time of an upload: 'soon'" in caplog.messages


def test_done_removes_the_shown_upload(queue: UploadQueue) -> None:
    queue.add(b"1", "jpg", Options())
    queue.take(NOW)

    queue.done()

    assert queue.shown() is None
    assert files(queue) == []


def test_done_without_a_queue(queue: UploadQueue) -> None:
    queue.done()

    assert not queue.folder.exists()  # nothing made for the photos of the library


def test_clear_drops_the_waiting(queue: UploadQueue) -> None:
    queue.add(b"1", "jpg", Options())
    shown = queue.take(NOW)
    queue.add(b"2", "jpg", Options())
    queue.add(b"3", "jpg", Options())

    assert queue.clear() == 2

    assert queue.waiting() == []
    assert queue.shown() == shown  # the one on the frame stays
    assert len(files(queue)) == 1


def test_apply_the_caption_of_an_album(queue: UploadQueue) -> None:
    queue.add(b"1", "jpg", Options(), group="a1")
    queue.add(b"2", "jpg", Options(), group="b2")
    queue.add(b"3", "jpg", Options(), group="a1")
    wedding = Options("18:00", True, "Wedding")

    assert queue.apply("a1", wedding) == 2

    assert [upload.options for upload in queue.waiting()] == [
        wedding,
        Options(),
        wedding,
    ]


def test_survives_a_restart(queue: UploadQueue) -> None:
    queue.add(b"1", "jpg", Options("2h", True, "Party"), "Bob", "a1")
    queue.take(NOW)
    queue.add(b"2", "jpg", Options())

    again = UploadQueue(queue.folder)

    assert again.shown() == queue.shown()
    assert again.waiting() == queue.waiting()


def test_damaged_file(queue: UploadQueue, caplog: pytest.LogCaptureFixture) -> None:
    queue.folder.mkdir()
    (queue.folder / STATE_NAME).write_text("{broken")

    assert queue.waiting() == []
    assert queue.shown() is None
    assert "The queue of the uploads can't be read" in caplog.text


def test_written_by_an_older_or_newer_version(queue: UploadQueue) -> None:
    queue.folder.mkdir()
    data = {"waiting": [{"file": "upload-1.jpg", "extra": 1}], "shown": None}
    (queue.folder / STATE_NAME).write_text(json.dumps(data))

    assert queue.waiting() == [Upload("upload-1.jpg")]


def test_kept_name(queue: UploadQueue) -> None:
    upload = Upload("upload-0123456789abcdef.heic")

    assert queue.kept_name(upload, NOW) == "20261226-100000-01234567.heic"


def times(word: str) -> bool:
    return word in {"2h", "18:00"}


@pytest.mark.parametrize(
    ("caption", "options"),
    [
        ("", Options()),
        ("Grandma", Options(caption="Grandma")),
        ("2h", Options("2h")),
        ("keep", Options(keep=True)),
        ("KEEP 18:00 Wedding  day", Options("18:00", True, "Wedding day")),
        ("2h keep At the beach", Options("2h", True, "At the beach")),
        ("2h 18:00 x", Options("2h", caption="18:00 x")),  # one time
        ("keep keep", Options(keep=True, caption="keep")),
        ("Beach 2h", Options(caption="Beach 2h")),  # only first words
    ],
)
def test_options_of_a_caption(caption: str, options: Options) -> None:
    assert options_of(caption, times) == options


def test_logs_nothing_for_a_missing_queue(
    queue: UploadQueue, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    assert queue.waiting() == []
    assert caplog.messages == []
