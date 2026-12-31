from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests_mock

from epiframe.photos.index import PhotoIndex
from epiframe.photos.info import PhotoInfo
from epiframe.photos.model import Details, Photo
from epiframe.photos.places import URL, PlaceNames
from epiframe.processing.imagemagick import ImageMagickError
from epiframe.update.info import photo_info, stamp_info
from tests.epiframe.photos.test_details import write_photo
from tests.epiframe.update.conftest import MakeConfig

TAKEN = datetime(2019, 7, 1, 12, 30)
PHOTO = Photo(
    "photos/a.jpg",
    "Local",
    datetime(2024, 5, 1, 10),
    Details(TAKEN, 40, 30, 50.0614, 19.9366),
)
KRAKOW = {"address": {"city": "Kraków", "country": "Polska"}}


@pytest.fixture
def index(tmp_path: Path) -> Iterator[PhotoIndex]:
    with PhotoIndex(tmp_path / "photos.db") as photo_index:
        yield photo_index


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(PlaceNames, "_last", -1.0)


@pytest.fixture
def original(tmp_path: Path) -> Path:
    path = tmp_path / "original.jpg"
    write_photo(path, original="2021:03:04 05:06:07")
    return path


def test_stamp_off_for_the_bot(
    make_config: MakeConfig,
    magick: MagicMock,
    index: PhotoIndex,
    original: Path,
) -> None:
    index.replace_source("Local", [PHOTO])
    config = make_config(info_place="1", info_caption="1")

    with requests_mock.Mocker() as mocker:  # no request: the place isn't asked for
        info = stamp_info(
            config,
            magick,
            index,
            original,
            photo=PHOTO,
            description="Rynek",
            source="Local folder",
        )

    assert info == PhotoInfo(TAKEN, caption="Rynek", source="Local folder")
    assert not mocker.called
    magick.comment.assert_not_called()


def test_the_whole_info_for_a_plugin(
    make_config: MakeConfig,
    magick: MagicMock,
    index: PhotoIndex,
    original: Path,
) -> None:
    """A plugin with ``photo_info``: the place and the comment with the stamp
    off."""
    index.replace_source("Local", [PHOTO])
    magick.comment.return_value = "Grandma"
    config = make_config(show_photo_info="0")

    with requests_mock.Mocker() as mocker:
        mocker.get(URL, json=KRAKOW)
        info = stamp_info(config, magick, index, original, photo=PHOTO, full=True)

    assert info == PhotoInfo(TAKEN, "Kraków, Polska", "Grandma")


def test_stamp_off_no_image_comment(
    make_config: MakeConfig, magick: MagicMock, index: PhotoIndex, original: Path
) -> None:
    config = make_config(info_caption="1")

    info = photo_info(config, magick, index, original, photo=None)

    assert info.caption == ""
    magick.comment.assert_not_called()  # ImageMagick only for the stamp


def test_details_of_the_index(
    make_config: MakeConfig,
    magick: MagicMock,
    index: PhotoIndex,
    original: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    index.replace_source("Local", [PHOTO])
    config = make_config(
        show_photo_info="1", info_place="1", info_caption="1", language="pl"
    )

    with requests_mock.Mocker() as mocker:
        mocker.get(URL, json=KRAKOW)
        info = stamp_info(
            config, magick, index, original, photo=PHOTO, description="Frame 3 Rynek"
        )

    assert info == PhotoInfo(TAKEN, "Kraków, Polska", "Rynek")
    assert mocker.last_request.qs["accept-language"] == ["pl"]
    magick.comment.assert_not_called()  # the description is the caption
    assert caplog.messages == ["Getting photo info...", "Success!"]


def test_details_of_the_file(
    make_config: MakeConfig, magick: MagicMock, index: PhotoIndex, original: Path
) -> None:
    magick.comment.return_value = "Grandma"
    config = make_config(show_photo_info="1", info_place="1", info_caption="1")

    # not in the index (or not checked yet), no GPS in the file: no request
    info = photo_info(config, magick, index, original, photo=PHOTO)

    assert info == PhotoInfo(datetime(2021, 3, 4, 5, 6, 7), "", "Grandma")
    magick.comment.assert_called_once_with(str(original))


def test_only_what_is_wanted(
    make_config: MakeConfig, magick: MagicMock, index: PhotoIndex, original: Path
) -> None:
    index.replace_source("Local", [PHOTO])
    config = make_config(show_photo_info="1", info_date="0")

    info = photo_info(config, magick, index, original, photo=PHOTO)

    assert info == PhotoInfo(TAKEN)  # the date for the bot; the stamp leaves it out
    magick.comment.assert_not_called()


def test_unreadable_comment(
    make_config: MakeConfig, magick: MagicMock, index: PhotoIndex, original: Path
) -> None:
    magick.comment.side_effect = ImageMagickError("broken")
    config = make_config(show_photo_info="1", info_caption="1")

    info = photo_info(config, magick, index, original, photo=None)

    assert info is not None
    assert info.caption == ""


@pytest.mark.usefixtures("original")
def test_failure_is_logged(
    make_config: MakeConfig,
    magick: MagicMock,
    index: PhotoIndex,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(photo: Photo) -> None:
        raise OSError("disk error")

    monkeypatch.setattr(index, "details", broken)

    config = make_config(show_photo_info="1")

    info = stamp_info(config, magick, index, Path("original.jpg"), photo=PHOTO)

    assert info is None
    assert caplog.messages == ["Getting photo info...", "Fail! disk error"]
