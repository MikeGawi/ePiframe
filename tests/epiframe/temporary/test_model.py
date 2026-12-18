from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from epiframe.temporary.model import (
    Content,
    ContentFile,
    Kind,
    Layout,
    picture_file,
)

NOW = datetime(2026, 12, 15, 17, 0).astimezone()
MESSAGE = Content(Kind.MESSAGE, NOW + timedelta(hours=1), "Dinner", Layout.STRIP)
IMAGE = Content(Kind.IMAGE, NOW + timedelta(minutes=5), image="/photos/a.jpg")


def test_kind_label() -> None:
    assert Kind.MESSAGE.label == "Message"
    assert Kind.IMAGE.label == "Image"


def test_layout_values() -> None:
    assert Layout.values() == ["screen", "strip"]


def test_active_and_ended() -> None:
    assert MESSAGE.active(NOW)
    assert not MESSAGE.active(MESSAGE.until)
    ended = MESSAGE.ended(NOW)
    assert ended.until == NOW
    assert not ended.active(NOW)
    assert ended.text == "Dinner"
    assert MESSAGE.ended(MESSAGE.until + timedelta(hours=1)) == MESSAGE  # over


@pytest.mark.parametrize("content", [MESSAGE, IMAGE, replace(IMAGE, owner="spotify")])
def test_json(content: Content) -> None:
    assert Content.from_json(content.to_json()) == content


def test_json_of_older_versions() -> None:
    data = IMAGE.to_json()
    del data["owner"]

    assert Content.from_json(data).owner == ""


def test_file(tmp_path: Path) -> None:
    file = ContentFile(tmp_path / "temporary.json")
    assert file.read() is None

    file.save(MESSAGE)
    assert file.read() == MESSAGE

    file.remove()
    assert file.read() is None
    file.remove()  # nothing to remove


@pytest.mark.parametrize(
    "text", ["", "[]", "{}", '{"kind": "song", "until": 1}', '{"kind": "image"}']
)
def test_damaged_file(tmp_path: Path, text: str) -> None:
    path = tmp_path / "temporary.json"
    path.write_text(text)

    assert ContentFile(path).read() is None


def test_picture_file() -> None:
    target = Path("/photos/photo.bmp")

    assert picture_file(target) == Path("/photos/temporary_photo.bmp")
