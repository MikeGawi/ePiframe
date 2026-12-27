from collections.abc import Iterator
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

from epiframe.config.manager import ConfigManager
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Details, Photo
from epiframe.photos.selection import Selection
from epiframe.sources.local import LOCAL_SOURCE
from epiframe.update import order
from epiframe.update.cadence import Turn

CREATED = datetime(2024, 5, 1)
ALBUM = "plugin:album"
PHOTOS = [Photo(f"{name}.jpg", ALBUM, CREATED) for name in "abc"]
A, B, C = PHOTOS
NEW = Photo("new.jpg", ALBUM, datetime.now() - timedelta(days=1))
OLD = Photo("old.jpg", ALBUM, datetime.now() - timedelta(days=order.NEW_DAYS + 1))


@pytest.fixture
def index(config: ConfigManager) -> Iterator[PhotoIndex]:
    with PhotoIndex(config.get("photo_db_file")) as photo_index:
        photo_index.replace_source(ALBUM, PHOTOS)
        photo_index.replace_source(ALBUM, [*PHOTOS, OLD, NEW])  # found later
        photo_index.mark_shown(A, Selection())
        yield photo_index


def pick(config: ConfigManager, index: PhotoIndex, turn: Turn | None = None) -> Photo:
    photo = order.pick(
        config, index, turn or Turn(Selection()), after=None, exclude=None
    )
    assert photo is not None
    return photo


def test_series_gap(config: ConfigManager) -> None:
    assert order.series_gap(config) == timedelta(minutes=10)
    config.set("no_series_minutes", "0")
    assert order.series_gap(config) is None


def test_a_new_photo_first(config: ConfigManager, index: PhotoIndex) -> None:
    assert pick(config, index) == NEW
    assert order.is_new(config, index, NEW)
    assert not order.is_new(config, index, OLD)  # taken before the new days

    # shown first, it doesn't move the order of the others
    index.mark_shown(NEW, Selection(), remember=False)

    assert pick(config, index) == B


def test_new_photos_first_off(config: ConfigManager, index: PhotoIndex) -> None:
    config.set("new_photos_first", "0")

    assert pick(config, index) == B
    assert not order.is_new(config, index, NEW)


def test_no_new_photos_in_a_cadence_turn(config: ConfigManager) -> None:
    random = MagicMock(spec=PhotoIndex)
    random.random_photo.return_value = C

    assert pick(config, random, Turn(Selection(), usual=False)) == C
    random.new_photo.assert_not_called()


def test_random_without_series(config: ConfigManager) -> None:
    config.set("randomize", "1")
    random = MagicMock(spec=PhotoIndex)
    random.new_photo.return_value = None
    random.random_photo.return_value = C

    assert pick(config, random) == C

    random.random_photo.assert_called_once_with(
        Selection(), exclude=None, apart=timedelta(minutes=10)
    )


def test_local_photos_are_new_once_read(config: ConfigManager) -> None:
    local = Photo("photos/new.jpg", LOCAL_SOURCE, datetime.now())
    with PhotoIndex(config.get("photo_db_file")) as index:
        index.replace_source(LOCAL_SOURCE, [])
        index.replace_source(LOCAL_SOURCE, [local])
        assert not order.is_new(config, index, local)

        index.set_details([Photo(local.id, local.source, local.created, Details())])

        assert order.is_new(config, index, local)
