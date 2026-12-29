"""The new photos of the index and the random pick without series."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from epiframe.photos import index as index_module
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Details, Photo
from epiframe.photos.selection import Selection

START = datetime(2024, 1, 1, 12)
SINCE = START - timedelta(days=30)
TAKEN = START + timedelta(hours=1)


def photo(name: str, day: int = 0, source: str = "Local") -> Photo:
    return Photo(name, source, START + timedelta(days=day))


def taken(item: Photo, minutes: int) -> Photo:
    return Photo(
        item.id,
        item.source,
        item.created,
        Details(taken=TAKEN + timedelta(minutes=minutes)),
    )


FIRST = [photo("a.jpg"), photo("b.jpg")]  # the first scan of the source
NEW = photo("new.jpg", 1)


@pytest.fixture
def index(tmp_path: Path) -> Iterator[PhotoIndex]:
    with PhotoIndex(tmp_path / "photos.db") as photo_index:
        photo_index.replace_source("Local", FIRST)
        yield photo_index


def new(index: PhotoIndex, selection: Selection | None = None) -> Photo | None:
    return index.new_photo(selection or Selection(), SINCE)


def test_the_first_scan_has_no_new_photos(index: PhotoIndex) -> None:
    assert new(index) is None
    assert not index.is_new(FIRST[0], SINCE)


def test_a_photo_found_after_the_first_scan_is_new(index: PhotoIndex) -> None:
    index.replace_source("Local", [*FIRST, NEW, photo("later.jpg", 2)])

    assert new(index) == NEW  # the first found
    assert index.is_new(NEW, SINCE)
    assert index.new_photo(Selection(), SINCE, exclude=NEW) == photo("later.jpg", 2)
    assert index.new_photo(Selection(), START + timedelta(days=3)) is None  # older
    assert new(index, Selection(after=START + timedelta(days=1, hours=1))) == photo(
        "later.jpg", 2
    )


def test_a_shown_photo_is_not_new(index: PhotoIndex) -> None:
    index.add_photos([NEW])

    index.mark_shown(NEW, Selection())

    assert new(index) is None
    assert not index.is_new(NEW, SINCE)


def test_unread_sources_wait_for_the_details(index: PhotoIndex) -> None:
    index.add_photos([NEW])
    assert index.new_photo(Selection(), SINCE, ["Local"]) is None
    assert not index.is_new(NEW, SINCE, ["Local"])

    index.set_details([taken(NEW, 0)])

    assert index.new_photo(Selection(), SINCE, ["Local"]) == NEW
    assert index.is_new(NEW, SINCE, ["Local"])
    # taken long ago: an old photo copied in
    index.set_details(
        [Photo(NEW.id, NEW.source, NEW.created, Details(START.replace(2000)))]
    )
    assert index.new_photo(Selection(), SINCE, ["Local"]) is None


def test_added_photos_of_a_source_not_scanned_yet(index: PhotoIndex) -> None:
    index.add_photos([photo("f1", source="Drive")])  # its first listing
    index.add_photos([photo("f2", source="Drive"), NEW])

    assert new(index) == NEW


def test_the_whole_listing_ends_the_first_scan(index: PhotoIndex) -> None:
    index.stage("Drive", [photo("f1", source="Drive")])
    index.apply_listing("Drive")

    index.add_photos([photo("f2", source="Drive")])

    assert new(index) == photo("f2", source="Drive")


def test_the_end_of_a_full_local_scan_ends_the_first_scan(tmp_path: Path) -> None:
    with PhotoIndex(tmp_path / "photos.db") as index:
        index.add_photos([photo("/p/a.jpg")])  # folder by folder
        index.add_photos([photo("/p/b.jpg")])
        assert new(index) is None

        index.keep_folders("Local", ["/p"])
        index.add_photos([photo("/p/c.jpg", 1)])

        assert new(index) == photo("/p/c.jpg", 1)


def test_a_removed_source_is_scanned_again(index: PhotoIndex) -> None:
    index.keep_sources([])

    index.add_photos([NEW])

    assert new(index) is None


def test_the_sources_of_an_older_index_were_scanned(tmp_path: Path) -> None:
    path = tmp_path / "photos.db"
    with PhotoIndex(path) as index:
        index.add_photos([photo("a.jpg")])  # not scanned
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("DROP INDEX photos_fresh")
        connection.execute("ALTER TABLE photos DROP COLUMN fresh")
        connection.execute("PRAGMA user_version = 5")

    with PhotoIndex(path) as index:
        index.add_photos([NEW])

        assert new(index) == NEW


# ------------------------------------------------------------ no series


@pytest.fixture
def series(tmp_path: Path) -> Iterator[PhotoIndex]:
    """``a.jpg`` on the frame; ``near`` taken 5 minutes after it, ``far`` an
    hour, ``unknown`` without the time taken."""
    with PhotoIndex(tmp_path / "photos.db") as photo_index:
        photo_index.replace_source(
            "Local",
            [
                taken(photo("a.jpg"), 0),
                taken(photo("near.jpg"), 5),
                taken(photo("far.jpg"), 60),
                photo("unknown.jpg"),
            ],
        )
        photo_index.set_on_frame(photo("a.jpg"))
        yield photo_index


def picks(index: PhotoIndex, *names: str | None) -> MagicMock:
    """The random picks return ``names`` one after the other."""
    pick = MagicMock(side_effect=[photo(name) if name else None for name in names])
    index._random_pick = pick  # type: ignore[method-assign]
    return pick


def test_a_photo_of_the_series_is_drawn_again(series: PhotoIndex) -> None:
    pick = picks(series, "near.jpg", "near.jpg", "far.jpg")

    assert series.random_photo(Selection(), apart=timedelta(minutes=10)) == photo(
        "far.jpg"
    )
    assert pick.call_count == 3


def test_a_photo_of_the_series_is_kept_after_the_tries(series: PhotoIndex) -> None:
    pick = picks(series, *["near.jpg"] * (index_module.SERIES_TRIES + 1))

    assert series.random_photo(Selection(), apart=timedelta(minutes=10)) == photo(
        "near.jpg"
    )
    assert pick.call_count == index_module.SERIES_TRIES + 1


def test_photos_without_the_time_taken_are_not_compared(series: PhotoIndex) -> None:
    picks(series, "unknown.jpg")

    assert series.random_photo(Selection(), apart=timedelta(minutes=10)) == photo(
        "unknown.jpg"
    )

    series.set_on_frame(photo("unknown.jpg"))
    pick = picks(series, "near.jpg")

    assert series.random_photo(Selection(), apart=timedelta(minutes=10)) == photo(
        "near.jpg"
    )
    assert pick.call_count == 1


def test_no_photo_to_draw_again(series: PhotoIndex) -> None:
    picks(series, None)

    assert series.random_photo(Selection(), apart=timedelta(minutes=10)) is None


def test_without_a_gap_the_series_are_kept(series: PhotoIndex) -> None:
    pick = picks(series, "near.jpg")

    assert series.random_photo(Selection()) == photo("near.jpg")
    assert pick.call_count == 1


def test_the_photo_on_the_frame_is_not_drawn(series: PhotoIndex) -> None:
    series.mark_shown(photo("far.jpg"), Selection())  # the last usual one

    drawn = {series.random_photo(Selection()) for _ in range(30)}

    assert photo("a.jpg") not in drawn
