from datetime import datetime
from pathlib import Path

import pytest

from epiframe.photos import stamp
from epiframe.photos.info import PhotoInfo

TAKEN = datetime(2019, 7, 1, 12, 30)
FULL = PhotoInfo(
    TAKEN,
    "Kraków",
    "Rynek",
    PhotoInfo(TAKEN, "Wieliczka", "Mine", source="Google Drive"),
    source="Local folder",
)


class Settings:
    def __init__(self, **values: str) -> None:
        self.values = {
            "show_photo_info": "1",
            "info_date": "1",
            "info_place": "1",
            "info_caption": "1",
        } | values

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


def test_shown_only_the_chosen_parts() -> None:
    shown = FULL.shown(date=False, place=True, caption=False)

    assert shown == PhotoInfo(place="Kraków", second=PhotoInfo(place="Wieliczka"))


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"show_photo_info": "0"}, None),
        ({}, FULL.shown(date=True, place=True, caption=True)),
        (
            {"info_date": "0", "info_place": "0"},
            PhotoInfo(caption="Rynek", second=PhotoInfo(caption="Mine")),
        ),
    ],
)
def test_stamp_shows_its_settings(
    values: dict[str, str], expected: PhotoInfo | None
) -> None:
    assert stamp.shown_info(Settings(**values), FULL) == expected


def test_stamp_without_info() -> None:
    assert stamp.shown_info(Settings(), None) is None


def test_bot_caption_of_a_pair() -> None:
    caption = FULL.bot_caption("en")

    assert caption == (
        "Rynek | Mine\n1 July 2019 · Kraków | 1 July 2019 · Wieliczka\n"
        "Local folder | Google Drive"
    )


def test_bot_caption_of_a_photo_without_info() -> None:
    assert PhotoInfo(source="Uploaded").bot_caption("en") == "Uploaded"
    assert PhotoInfo().bot_caption("en") == ""


def test_source_is_kept_in_the_file(tmp_path: Path) -> None:
    path = tmp_path / "info.json"
    FULL.write(path)

    assert PhotoInfo.read(path) == FULL
