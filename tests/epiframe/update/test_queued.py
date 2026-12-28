from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from epiframe.config.manager import ConfigManager
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Details, Photo
from epiframe.photos.queue import Entry, State
from epiframe.photos.selection import Selection
from epiframe.update.fetch import Fetched, Fetcher, Originals
from epiframe.update.queued import ATTEMPTS, QueuedPhotos, Taken

CREATED = datetime(2024, 5, 1)
ALBUM = "plugin:album"
PHOTOS = [Photo(f"{name}.jpg", ALBUM, CREATED) for name in "abcde"]
A, B, C, D, E = PHOTOS


@pytest.fixture
def index(config: ConfigManager) -> Iterator[PhotoIndex]:
    with PhotoIndex(config.get("photo_db_file")) as photo_index:
        photo_index.replace_source(ALBUM, PHOTOS)
        yield photo_index


@pytest.fixture
def fetcher() -> MagicMock:
    mock: MagicMock = MagicMock(spec=Fetcher)
    mock.fetch.side_effect = lambda photo: Fetched(Path(photo.id), "live")
    return mock


@pytest.fixture
def queue(config: ConfigManager, magick: MagicMock, fetcher: MagicMock) -> QueuedPhotos:
    return QueuedPhotos(config, fetcher, Originals(config, magick))


def cached(index: PhotoIndex, photo: Photo, *, shown: bool = False) -> int:
    """A queued (or pooled) entry with its file in the cache."""
    entry = index.enqueue(photo, State.PENDING)
    path = Path("cache", f"photo_{entry}.jpg")
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(photo.id.encode())
    index.set_ready(entry, str(path), "#hot", 5)
    if shown:
        index.set_shown(entry)
    return entry


def test_on(config: ConfigManager, queue: QueuedPhotos) -> None:
    assert queue.on
    config.set("prefetch_photos", "0")
    assert not queue.on


def test_take_a_cached_file(index: PhotoIndex, queue: QueuedPhotos) -> None:
    entry = cached(index, A)

    taken = queue.take(index, Selection())

    assert taken is not None
    assert taken.photo == A
    assert taken.fetched == Fetched(Path("origphoto.jpg"), "#hot")
    assert Path("origphoto.jpg").read_bytes() == b"a.jpg"
    assert index.queued() == []
    assert [pooled.entry for pooled in index.pooled()] == [entry]


def test_take_an_entry_without_a_file(
    index: PhotoIndex, queue: QueuedPhotos, fetcher: MagicMock
) -> None:
    index.enqueue(A, State.READY)
    index.enqueue(B, State.PENDING)  # its file is being fetched

    first = queue.take(index, Selection())
    second = queue.take(index, Selection())

    assert first == Taken(A, Fetched(Path("a.jpg"), "live"), index_entry(first))
    assert second is not None
    assert second.photo == B
    assert fetcher.fetch.call_count == 2
    assert index.pooled() == []


def index_entry(taken: Taken | None) -> Entry | None:
    assert taken is not None
    return taken.entry


def test_entries_that_dont_fit_are_dropped(
    index: PhotoIndex, queue: QueuedPhotos, caplog: pytest.LogCaptureFixture
) -> None:
    index.set_on_frame(A)
    on_frame = cached(index, A)
    index.enqueue(Photo("gone.jpg", ALBUM, CREATED), State.READY)
    for _ in range(2):  # broken
        index.converted(A, [B])
    index.enqueue(B, State.READY)
    index.enqueue(C, State.READY)

    taken = queue.take(index, Selection())

    assert taken is not None
    assert taken.photo == C
    assert not Path("cache", f"photo_{on_frame}.jpg").exists()
    assert f"Skipped, it couldn't be converted:\n{B}" in caplog.messages
    assert index.random_photo(Selection(), exclude=C) != B  # shown in the cycle


def test_failed_files(
    index: PhotoIndex,
    queue: QueuedPhotos,
    fetcher: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fetcher.fetch.side_effect = OSError("no network")
    for photo in PHOTOS:
        index.enqueue(photo, State.PENDING)

    assert queue.take(index, Selection()) is None

    assert fetcher.fetch.call_count == ATTEMPTS
    assert [entry.photo for entry in index.queued()] == [D, E]
    assert "Fail! The queued photo wasn't retrieved: no network" in caplog.messages


def test_empty_queue(index: PhotoIndex, queue: QueuedPhotos) -> None:
    assert queue.take(index, Selection()) is None


def test_pool_round(
    index: PhotoIndex, queue: QueuedPhotos, caplog: pytest.LogCaptureFixture
) -> None:
    for photo in (A, B, C):
        cached(index, photo, shown=True)
    index.set_on_frame(C)

    shown = []
    for _ in range(4):
        taken = queue.from_pool(index)
        assert taken is not None
        assert taken.pooled
        index.set_on_frame(taken.photo)
        shown.append(taken.photo)

    assert shown == [A, B, C, A]
    assert Path("origphoto.jpg").read_bytes() == b"a.jpg"
    assert "No new photo can be got: one shown before again" in caplog.text


def test_pool_files_gone(index: PhotoIndex, queue: QueuedPhotos) -> None:
    gone = cached(index, A, shown=True)
    Path("cache", f"photo_{gone}.jpg").unlink()
    cached(index, B, shown=True)
    index.set_on_frame(B)

    assert queue.from_pool(index) is None  # only the photo on the frame
    assert [entry.photo for entry in index.pooled()] == [B]


def test_forget(index: PhotoIndex, queue: QueuedPhotos) -> None:
    entry = cached(index, A, shown=True)
    (pooled,) = index.pooled()

    queue.forget(index, pooled)

    assert index.pooled() == []
    assert not Path("cache", f"photo_{entry}.jpg").exists()


def test_pooled_file_of_a_photo_shown_before(
    index: PhotoIndex, queue: QueuedPhotos
) -> None:
    cached(index, A, shown=True)
    entry = cached(index, B, shown=True)
    Path("cache", f"photo_{entry}.jpg").unlink()  # gone

    assert queue.pooled_file(index, A) == Fetched(Path("origphoto.jpg"), "#hot")
    assert Path("origphoto.jpg").read_bytes() == b"a.jpg"
    assert [pooled.photo for pooled in index.pooled()] == [A, B]  # the same order
    assert queue.pooled_file(index, B) is None
    assert queue.pooled_file(index, C) is None
    changed = Photo(A.id, A.source, datetime(2024, 6, 1))
    assert queue.pooled_file(index, changed) is None  # another version of it


def test_take_matching(index: PhotoIndex, queue: QueuedPhotos) -> None:
    index.enqueue(A, State.READY)
    index.enqueue(B, State.READY)
    index.enqueue(C, State.READY)
    index.enqueue(D, State.READY)
    index.set_details(
        [
            Photo(photo.id, photo.source, photo.created, Details(width=3, height=4))
            for photo in (A, B, C, D)
        ]
    )
    index.converted(A, [B])
    index.converted(A, [B])  # broken

    taken = queue.take_matching(index, Selection(portrait=True), A)

    assert taken is not None
    assert taken.photo == C
    assert [entry.photo for entry in index.queued()] == [A, B, D]
    assert queue.take_matching(index, Selection(portrait=False), A) is None
