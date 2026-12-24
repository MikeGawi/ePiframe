from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.photos.queue import Entry, State
from epiframe.photos.selection import Selection

CREATED = datetime(2024, 5, 1, 10, 30)
PHOTOS = [Photo(f"{name}.jpg", "Local", CREATED) for name in "abc"]
A, B, C = PHOTOS


@pytest.fixture
def index(tmp_path: Path) -> Iterator[PhotoIndex]:
    with PhotoIndex(tmp_path / "photos.db") as photo_index:
        photo_index.replace_source("Local", PHOTOS)
        yield photo_index


def test_empty_queue(index: PhotoIndex) -> None:
    assert index.queued() == []
    assert index.pooled() == []
    assert index.cached_size() == 0
    assert index.cached_paths() == set()
    assert index.on_frame() is None


def test_entries_in_their_order(index: PhotoIndex) -> None:
    first = index.enqueue(A, State.READY)
    second = index.enqueue(B, State.PENDING)

    assert index.queued() == [
        Entry(first, A, State.READY),
        Entry(second, B, State.PENDING),
    ]


def test_ready_file(index: PhotoIndex) -> None:
    entry = index.enqueue(A, State.PENDING)

    assert index.set_ready(entry, "cache/photo_1.jpg", "#hot", 1000)

    assert index.queued() == [
        Entry(entry, A, State.READY, "cache/photo_1.jpg", "#hot", 1000)
    ]
    assert index.cached_size() == 1000
    assert index.cached_paths() == {"cache/photo_1.jpg"}
    assert not index.set_ready(entry, "other.jpg", "", 1)  # not pending anymore
    index.drop([entry])
    assert not index.set_ready(entry, "other.jpg", "", 1)  # gone


def test_shown_entries(index: PhotoIndex) -> None:
    cached = index.enqueue(A, State.PENDING)
    index.set_ready(cached, "cache/photo_1.jpg", "", 10)
    local = index.enqueue(B, State.READY)

    index.set_shown(cached)
    index.set_shown(local)

    assert index.queued() == []
    assert index.pooled() == [
        Entry(cached, A, State.SHOWN, "cache/photo_1.jpg", "", 10)
    ]  # a local photo has no file to keep


def test_rotate(index: PhotoIndex) -> None:
    entries = [index.enqueue(photo, State.PENDING) for photo in PHOTOS]
    for number, entry in enumerate(entries):
        index.set_ready(entry, f"photo_{number}.jpg", "", 1)
        index.set_shown(entry)

    newest = index.rotate(entries[0])

    assert newest > entries[-1]
    assert [entry.photo for entry in index.pooled()] == [B, C, A]


def test_on_frame(index: PhotoIndex) -> None:
    index.set_on_frame(A)
    index.set_on_frame(B)

    assert index.on_frame() == B


def test_unqueued_selection(index: PhotoIndex) -> None:
    index.enqueue(A, State.READY)
    index.enqueue(B, State.PENDING)
    shown = index.enqueue(C, State.PENDING)
    index.set_ready(shown, "photo_c.jpg", "", 1)
    index.set_shown(shown)  # in the pool: may be picked again

    assert index.count(Selection(unqueued=True)) == 1
    assert index.next_photo(Selection(unqueued=True)) == C
    assert index.count(Selection()) == len(PHOTOS)


def test_selects(index: PhotoIndex) -> None:
    assert index.selects(A, Selection())
    assert not index.selects(A, Selection(excluded=frozenset({"Local"})))
    assert not index.selects(Photo("a.jpg", "Local", datetime(2025, 1, 1)), Selection())
    assert not index.selects(Photo("x.jpg", "Local", CREATED), Selection())
