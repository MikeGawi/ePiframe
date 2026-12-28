from datetime import datetime
from pathlib import Path

import pytest

from epiframe.photos.info import MAX_CAPTION, PhotoInfo, caption_text, info_file

TAKEN = datetime(2024, 12, 15, 10, 30)
INFO = PhotoInfo(TAKEN, "Kraków, Polska", "Wigilia")


def test_empty_info() -> None:
    assert not PhotoInfo()
    assert PhotoInfo(caption="x")
    assert PhotoInfo().date("en") == ""
    assert PhotoInfo().stamp_lines("en") == []
    assert PhotoInfo().tile_lines("en") == []


@pytest.mark.parametrize(
    ("language", "date"),
    [
        ("en", "15 December 2024"),
        ("pl", "15 grudnia 2024"),
        ("cs", "15. prosince 2024"),
        ("xx", "15 December 2024"),  # unknown: English
    ],
)
def test_date(language: str, date: str) -> None:
    assert PhotoInfo(TAKEN).date(language) == date


def test_lines() -> None:
    assert INFO.stamp_lines("pl") == ["Wigilia", "15 grudnia 2024 · Kraków, Polska"]
    assert INFO.tile_lines("pl") == ["15 grudnia 2024", "Kraków, Polska", "Wigilia"]
    assert PhotoInfo(place="Kraków").stamp_lines("en") == ["Kraków"]
    assert PhotoInfo(TAKEN).tile_lines("en") == ["15 December 2024"]


def test_lines_of_a_pair() -> None:
    other = PhotoInfo(datetime(2023, 7, 1), "Gdańsk", "")
    pair = PhotoInfo(TAKEN, "Kraków", "Wigilia", second=other)

    assert pair.stamp_lines("en") == [
        "Wigilia",
        "15 December 2024 · Kraków | 1 July 2023 · Gdańsk",
    ]
    assert pair.tile_lines("en") == [
        "15 December 2024 | 1 July 2023",
        "Kraków | Gdańsk",
        "Wigilia",
    ]
    same_day = PhotoInfo(TAKEN, "Kraków", second=PhotoInfo(TAKEN, "Kraków", "Sanki"))
    assert same_day.stamp_lines("en") == ["Sanki", "15 December 2024 · Kraków"]
    assert PhotoInfo(second=PhotoInfo(caption="x"))


def test_file_of_a_pair(tmp_path: Path) -> None:
    path = tmp_path / "info_photo.json"
    pair = PhotoInfo(TAKEN, "Kraków", second=PhotoInfo(TAKEN, caption="Sanki"))

    pair.write(path)

    assert PhotoInfo.read(path) == pair


def test_file(tmp_path: Path) -> None:
    path = tmp_path / "info_photo.json"

    INFO.write(path)
    assert PhotoInfo.read(path) == INFO
    PhotoInfo().write(path)
    assert PhotoInfo.read(path) == PhotoInfo()
    assert [file.name for file in tmp_path.iterdir()] == ["info_photo.json"]


@pytest.mark.parametrize("content", [None, "not json", "[1]", '{"taken": "x"}'])
def test_unreadable_file(tmp_path: Path, content: str | None) -> None:
    path = tmp_path / "info.json"
    if content is not None:
        path.write_text(content)

    assert PhotoInfo.read(path) == PhotoInfo()


def test_info_file() -> None:
    assert info_file(Path("/a/photo.bmp")) == Path("/a/info_photo.json")


@pytest.mark.parametrize(
    ("text", "caption"),
    [
        ("", ""),
        ("  Beach\n with   friends ", "Beach with friends"),
        ("Frame 3", ""),
        ("frame 3 Grandma's birthday", "Grandma's birthday"),
        ("Grandma FRAME", "Grandma"),
        ("OLYMPUS DIGITAL CAMERA", ""),
        ("KODAK Digital Still Camera", ""),
        ("SONY DSC", ""),
        ("Digital camera at the zoo", "Digital camera at the zoo"),
        ("CREATOR: gd-jpeg v1.0 (using IJG JPEG v62)", ""),
        ("Created with GIMP", ""),
        ("LEAD Technologies Inc. V1.01", ""),
        ("AppleMark", ""),
        ("...", ""),
    ],
)
def test_caption(text: str, caption: str) -> None:
    assert caption_text(text, "Frame") == caption


def test_caption_without_a_hot_word() -> None:
    assert caption_text("Frame 3", "") == "Frame 3"
    assert caption_text("Frame 3", "  ") == "Frame 3"


def test_long_caption() -> None:
    caption = caption_text("word " * 100)

    assert len(caption) == MAX_CAPTION
    assert caption.endswith("word…")
