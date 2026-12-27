from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from epiframe.photos.history import HISTORY
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo

CREATED = datetime(2024, 5, 1, 10, 30)
PHOTOS = [Photo(f"{name}.jpg", "Local", CREATED) for name in "abcd"]
A, B, C, D = PHOTOS


@pytest.fixture
def index(tmp_path: Path) -> Iterator[PhotoIndex]:
    with PhotoIndex(tmp_path / "photos.db") as photo_index:
        photo_index.replace_source("Local", PHOTOS)
        yield photo_index


def show(index: PhotoIndex, *photos: Photo) -> None:
    for photo in photos:
        index.add_history(photo)


def test_nothing_shown_before(index: PhotoIndex) -> None:
    assert index.previous(None) is None
    show(index, A)
    assert index.previous(A) is None


def test_each_step_goes_further_back(index: PhotoIndex) -> None:
    show(index, A, B, C)

    assert index.previous(C) == (2, B)
    index.went_back(2)
    assert index.previous(B) == (1, A)
    index.went_back(1)
    assert index.previous(A) is None


def test_a_photo_change_goes_back_from_the_end(index: PhotoIndex) -> None:
    show(index, A, B, C)
    index.went_back(2)

    show(index, D)

    assert index.previous(D) == (3, C)


def test_the_photo_on_the_frame_is_passed_over(index: PhotoIndex) -> None:
    show(index, B, A, C, A)  # A again: from the offline pool

    assert index.previous(A) == (3, C)
    assert index.previous(None) == (3, C)


def test_removed_photos_are_passed_over(index: PhotoIndex) -> None:
    show(index, A, B, C)

    index.remove_photos("Local", ["b.jpg"])

    assert index.previous(C) == (1, A)


def test_the_photo_as_the_index_knows_it(index: PhotoIndex) -> None:
    show(index, A, B)
    changed = Photo("a.jpg", "Local", CREATED + timedelta(days=1))

    index.add_photos([changed])

    previous = index.previous(B)
    assert previous is not None
    assert previous[1].created == changed.created


def test_the_last_shown_are_kept(index: PhotoIndex) -> None:
    for _ in range(HISTORY):
        show(index, A, B)

    (kept,) = index._connection.execute("SELECT count(*) FROM history").fetchone()
    assert kept == HISTORY
