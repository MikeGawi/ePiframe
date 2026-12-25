import os
import random
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from epiframe.photos import index as index_module
from epiframe.photos.index import SCHEMA_VERSION, PhotoIndex, check_sqlite_version
from epiframe.photos.model import Details, Photo
from epiframe.photos.selection import Selection, Sorting

START = datetime(2024, 1, 1, 12)


def photo(name: str, day: int, source: str = "Local") -> Photo:
    return Photo(name, source, START + timedelta(days=day))


# found in this order; created on different days
PHOTOS = [photo("c.jpg", 2), photo("a.jpg", 0), photo("d.jpg", 3), photo("b.jpg", 1)]


@pytest.fixture(params=[index_module.PROBES, 0], ids=["probes", "offset"])
def picking(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> int:
    """Random picks by random rowids (with the offset when they miss) or only by
    the random offset."""
    probes: int = request.param
    monkeypatch.setattr(index_module, "PROBES", probes)
    return probes


@pytest.fixture
def index(tmp_path: Path) -> Iterator[PhotoIndex]:
    with PhotoIndex(tmp_path / "photos.db") as photo_index:
        photo_index.replace_source("Local", PHOTOS)
        yield photo_index


def names(photos: list[Photo | None]) -> list[str]:
    return [item.id if item else "-" for item in photos]


def sequence(index: PhotoIndex, selection: Selection, count: int) -> list[str]:
    shown = []
    for _ in range(count):
        current = index.next_photo(selection)
        assert current is not None
        index.mark_shown(current, selection)
        shown.append(current)
    return names(list(shown))


def test_schema_and_reopen(tmp_path: Path) -> None:
    path = tmp_path / "photos.db"
    with PhotoIndex(path) as index:
        index.replace_source("Local", PHOTOS)
    with PhotoIndex(str(path)) as index:
        assert index.count() == 4
    # the connection's own context manager commits but doesn't close it
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)


def test_opening_an_index_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "photos.db"
    with PhotoIndex(path) as index:
        index.replace_source("Local", PHOTOS)
    written = path.stat().st_mtime_ns
    os.utime(path, ns=(written - 10**9, written - 10**9))  # a second earlier

    with PhotoIndex(path) as index:
        assert index.count() == 4

    assert path.stat().st_mtime_ns == written - 10**9


def test_empty_index(tmp_path: Path) -> None:
    with PhotoIndex(tmp_path / "photos.db") as index:
        assert index.count() == 0
        assert index.next_photo(Selection()) is None
        assert index.random_photo(Selection()) is None
        assert index.last_shown() is None


def test_replace_source_updates_and_removes(index: PhotoIndex) -> None:
    changed = photo("a.jpg", 10)

    count = index.replace_source("Local", [changed, photo("e.jpg", 4), PHOTOS[0]])

    assert count == 3
    assert index.count() == 3
    # existing photos keep their place, new ones are appended
    assert sequence(index, Selection(), 3) == ["c.jpg", "a.jpg", "e.jpg"]
    assert index.last_shown() == photo("e.jpg", 4)
    # newest first: after the oldest (c.jpg) it starts over with a.jpg
    assert index.next_photo(Selection(sorting=Sorting.DESC), after=PHOTOS[0]) == changed


def test_replace_source_rejects_other_sources(index: PhotoIndex) -> None:
    with pytest.raises(ValueError, match=r"'x\.jpg' is not from source 'Local'"):
        index.replace_source("Local", [photo("e.jpg", 4), photo("x.jpg", 0, "Plugin")])

    # nothing was changed
    assert index.count() == 4


def test_sources_are_separate(index: PhotoIndex) -> None:
    index.replace_source("Plugin", [photo("a.jpg", 5, "Plugin")])

    assert index.count() == 5
    assert index.count_source("Local") == 4
    assert index.count_source("Plugin") == 1

    index.keep_sources(["Plugin"])
    assert index.count() == 1
    index.keep_sources([])
    assert index.count() == 0


@pytest.mark.parametrize(
    ("sorting", "expected"),
    [
        (Sorting.NONE, ["c.jpg", "a.jpg", "d.jpg", "b.jpg", "c.jpg"]),
        (Sorting.ASC, ["a.jpg", "b.jpg", "c.jpg", "d.jpg", "a.jpg"]),
        (Sorting.DESC, ["d.jpg", "c.jpg", "b.jpg", "a.jpg", "d.jpg"]),
    ],
)
def test_sequential_order_wraps(
    index: PhotoIndex, sorting: Sorting, expected: list[str]
) -> None:
    assert sequence(index, Selection(sorting=sorting), 5) == expected


def test_selection_filters_and_limit(index: PhotoIndex) -> None:
    between = Selection(after=START, before=START + timedelta(days=3))

    assert index.count(between) == 2  # strict: a.jpg (day 0) and d.jpg (day 3) out
    assert sequence(index, between, 3) == ["c.jpg", "b.jpg", "c.jpg"]
    # the limit takes the first photos in found order, then sorts them
    limited = Selection(limit=2, sorting=Sorting.ASC)
    assert index.count(limited) == 2
    assert sequence(index, limited, 2) == ["a.jpg", "c.jpg"]


def test_next_after_given_photo(index: PhotoIndex) -> None:
    # retry after a photo that couldn't be loaded
    assert index.next_photo(Selection(), after=PHOTOS[1]) == PHOTOS[2]


def test_next_after_removed_photo_continues_from_its_place(index: PhotoIndex) -> None:
    index.mark_shown(PHOTOS[1], Selection())  # a.jpg (2nd in found order)
    index.replace_source("Local", [p for p in PHOTOS if p.id != "a.jpg"])

    assert index.next_photo(Selection()) == PHOTOS[2]
    assert index.next_photo(Selection(sorting=Sorting.ASC)) == photo("b.jpg", 1)
    # a.jpg was the oldest: newest first starts over
    assert index.next_photo(Selection(sorting=Sorting.DESC)) == photo("d.jpg", 3)
    assert index.last_shown() == PHOTOS[1]


@pytest.mark.parametrize("sorting", list(Sorting))
def test_next_after_unknown_photo(index: PhotoIndex, sorting: Sorting) -> None:
    unknown = photo("x.jpg", 1, "Plugin")  # same time as b.jpg
    expected = {Sorting.NONE: "c.jpg", Sorting.ASC: "b.jpg", Sorting.DESC: "b.jpg"}

    result = index.next_photo(Selection(sorting=sorting), after=unknown)

    assert result is not None
    assert result.id == expected[sorting]


def test_mark_shown_of_unknown_photo(index: PhotoIndex) -> None:
    unknown = photo("x.jpg", 1, "Plugin")

    index.mark_shown(unknown, Selection())

    assert index.last_shown() == unknown
    assert index.next_photo(Selection()) == PHOTOS[0]


@pytest.mark.usefixtures("picking")
def test_random_cycle_shows_every_photo_once(index: PhotoIndex) -> None:
    selection = Selection()
    shown = []
    for _ in range(12):
        current = index.random_photo(selection)
        assert current is not None
        index.mark_shown(current, selection)
        shown.append(current.id)

    for cycle in range(3):
        assert sorted(shown[cycle * 4 : cycle * 4 + 4]) == sorted(p.id for p in PHOTOS)
    # the last photo of a cycle is not the first of the next one
    assert shown[3] != shown[4]
    assert shown[7] != shown[8]


@pytest.mark.usefixtures("picking")
def test_random_excludes_given_photo(index: PhotoIndex) -> None:
    picks = Counter(
        index.random_photo(Selection(), exclude=PHOTOS[0]) for _ in range(40)
    )

    assert PHOTOS[0] not in picks


@pytest.mark.usefixtures("picking")
def test_random_with_one_photo(tmp_path: Path) -> None:
    with PhotoIndex(tmp_path / "photos.db") as index:
        index.replace_source("Local", [PHOTOS[0]])
        for _ in range(3):
            assert index.random_photo(Selection()) == PHOTOS[0]
            index.mark_shown(PHOTOS[0], Selection())


@pytest.mark.usefixtures("picking")
def test_random_respects_selection(index: PhotoIndex) -> None:
    only_b = Selection(after=START, before=START + timedelta(days=2))

    assert {index.random_photo(only_b) for _ in range(10)} == {photo("b.jpg", 1)}


@pytest.mark.usefixtures("picking")
def test_new_cycle_only_resets_the_selection(index: PhotoIndex) -> None:
    index.mark_shown(PHOTOS[0], Selection())  # c.jpg shown, outside the selection below
    only_b = Selection(after=START, before=START + timedelta(days=2))

    index.mark_shown(photo("b.jpg", 1), only_b)  # last unshown of the selection
    index.mark_shown(photo("b.jpg", 1), only_b)  # starts a new cycle of the selection

    # c.jpg is still shown: random picks among the other photos first
    picks = {
        index.random_photo(Selection(), exclude=photo("b.jpg", 1)) for _ in range(30)
    }
    assert picks == {PHOTOS[1], PHOTOS[2]}


@pytest.mark.usefixtures("picking")
@pytest.mark.parametrize("gap", [False, True])
def test_random_is_uniform(tmp_path: Path, gap: bool) -> None:
    photos = [photo(f"{number}.jpg", number) for number in range(6)]
    randomness = random.Random(7)  # noqa: S311 (test data)
    with PhotoIndex(tmp_path / "photos.db", randomness) as index:
        index.replace_source("Local", photos)
        if gap:  # rowids 2-4 gone: the photos after them must not get their chance
            index.replace_source("Local", photos[:2] + photos[5:])
        picks = Counter(index.random_photo(Selection()) for _ in range(3000))

    # the offset pick uses SQLite's random(): wide bounds (> 5 standard deviations)
    expected = 3000 / len(picks)
    assert len(picks) == (3 if gap else 6)
    assert all(0.75 * expected < count < 1.25 * expected for count in picks.values())


def test_random_skips_unknown_photo(index: PhotoIndex) -> None:
    unknown = photo("gone.jpg", 7)

    assert index.random_photo(Selection(), exclude=unknown) in PHOTOS


def test_random_in_empty_index(tmp_path: Path) -> None:
    with PhotoIndex(tmp_path / "photos.db") as index:
        assert index.random_photo(Selection(), exclude=PHOTOS[0]) is None


def test_random_with_a_limit(index: PhotoIndex) -> None:
    first_two = Selection(limit=2)  # the first two found: c.jpg, a.jpg

    assert {index.random_photo(first_two) for _ in range(20)} <= set(PHOTOS[:2])


def plan(
    index: PhotoIndex, query: str, parameters: dict[str, object] | tuple[object, ...]
) -> str:
    rows = index._connection.execute(f"EXPLAIN QUERY PLAN {query}", parameters)
    return " | ".join(row[-1] for row in rows)


def test_queries_read_only_what_they_need(index: PhotoIndex) -> None:
    connection = index._connection
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
    assert "photos_shown" in tables

    # the bounds of the rowid probes come from the tree (together: a table scan)
    bounds = plan(
        index,
        "SELECT (SELECT min(rowid) FROM photos), (SELECT max(rowid) FROM photos)",
        {},
    )
    assert "SCAN photos" not in bounds
    # "any unshown photo?" of mark_shown and the random offset use the flag's index
    unshown = plan(
        index,
        f"{PhotoIndex._candidates(Selection())} SELECT EXISTS"  # noqa: S608
        " (SELECT 1 FROM candidates WHERE shown = 0)",
        {"after": None, "before": None, "limit": None},
    )
    assert "USING COVERING INDEX photos_shown (shown=?)" in unshown


def test_add_photos_appends_and_updates(index: PhotoIndex) -> None:
    index.add_photos([photo("e.jpg", 4), photo("a.jpg", 9)])

    assert index.count() == 5
    assert index.next_photo(Selection(), after=PHOTOS[-1]) == photo("e.jpg", 4)
    # newest first: after the oldest (b.jpg) it starts over with the updated a.jpg
    newest = index.next_photo(Selection(sorting=Sorting.DESC), after=PHOTOS[3])
    assert newest == photo("a.jpg", 9)


def test_remove_photos(index: PhotoIndex) -> None:
    index.remove_photos("Local", ["a.jpg", "missing.jpg"])
    index.remove_photos("Plugin", ["b.jpg"])

    assert index.count() == 3
    assert index.child_ids("Local", "a") == set()


def test_child_ids(tmp_path: Path) -> None:
    with PhotoIndex(tmp_path / "photos.db") as index:
        index.add_photos(
            [
                photo("photos/a.jpg", 0),
                photo("photos/b.jpg", 0),
                photo("photos/sub/c.jpg", 0),
                photo("photos0/d.jpg", 0),
                photo("photos/e.jpg", 0, "Plugin"),
            ]
        )

        assert index.child_ids("Local", "photos/") == {"photos/a.jpg", "photos/b.jpg"}
        assert index.child_ids("Local", "photos/sub/") == {"photos/sub/c.jpg"}
        assert index.child_ids("Local", "other/") == set()


def test_source_state(index: PhotoIndex) -> None:
    assert index.source_state("Local") == {}

    index.set_source_state("Local", {"a": "1", "b": "2"})
    index.set_source_state("Local", {"a": "3"})
    index.set_source_state("Plugin", {"a": "x"})
    index.remove_source_state("Local", ["b", "missing"])

    assert index.source_state("Local") == {"a": "3"}
    assert index.source_state("Plugin") == {"a": "x"}

    index.keep_sources(["Local"])
    assert index.source_state("Plugin") == {}


def test_batch_is_one_transaction(index: PhotoIndex) -> None:
    def failing_batch() -> None:
        with index.batch():
            index.add_photos([photo("e.jpg", 4)])
            index.replace_source("Plugin", [photo("p.jpg", 0, "Plugin")])
            index.set_source_state("Local", {"a": "1"})
            raise RuntimeError

    with pytest.raises(RuntimeError):
        failing_batch()

    assert index.count() == 4
    assert index.source_state("Local") == {}

    with index.batch():
        index.add_photos([photo("e.jpg", 4)])
        index.set_source_state("Local", {"a": "1"})

    assert index.count() == 5
    assert index.source_state("Local") == {"a": "1"}


def test_sqlite_version_check() -> None:
    check_sqlite_version()
    check_sqlite_version((3, 35, 0))
    with pytest.raises(
        RuntimeError, match=r"SQLite 3\.35\.0 or newer .* found 3\.27\.2"
    ):
        check_sqlite_version((3, 27, 2))


# --------------------------------------------------------------- broken photos


def test_broken_photo(tmp_path: Path) -> None:
    now = datetime(2026, 12, 11, 12)
    created = datetime(2024, 5, 1)
    good, bad = Photo("good", "Local", created), Photo("bad", "Local", created)
    with PhotoIndex(tmp_path / "photos.db") as index:

        def broken(photo: Photo, days: int = 0) -> bool:
            return index.is_broken(photo, now + timedelta(days=days))

        index.converted(good, [bad], now)
        assert not broken(bad)  # the first failure may be an accident
        index.converted(good, [bad], now)
        assert broken(bad)
        assert not broken(good)
        assert not broken(bad, days=31)  # another chance

        changed = Photo("bad", "Local", datetime(2025, 5, 1))
        assert not broken(changed)
        index.converted(good, [changed], now)
        assert not broken(changed)  # counted again
        index.converted(good, [changed], now)
        assert broken(changed)

        index.converted(changed, [], now)  # it works after all
        assert not broken(changed)


def test_old_failures_are_forgotten(tmp_path: Path) -> None:
    now = datetime(2026, 12, 11, 12)
    good = Photo("good", "Local", now)
    bad = Photo("bad", "Local", now)
    with PhotoIndex(tmp_path / "photos.db") as index:
        index.converted(good, [bad], now - timedelta(days=31))
        index.converted(good, [], now)

        index.converted(good, [bad], now)

        assert not index.is_broken(bad, now)


# ------------------------------------------------------------------- details

TAKEN = datetime(2010, 6, 1, 9)
DETAILS = Details(TAKEN, 30, 40, 50.06, -19.94)


def with_details(item: Photo, details: Details | None = DETAILS) -> Photo:
    return replace(item, details=details)


def detail_row(
    index: PhotoIndex, name: str, source: str = "Local"
) -> tuple[object, ...]:
    row: tuple[object, ...] = index._connection.execute(
        "SELECT created, taken, width, height, latitude, longitude, checked, date"
        " FROM photos WHERE source = ? AND id = ?",
        (source, name),
    ).fetchone()
    return row


V4_SCHEMA = """
CREATE TABLE photos (source TEXT NOT NULL, id TEXT NOT NULL, created TEXT NOT NULL,
    shown INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (source, id));
CREATE INDEX photos_created ON photos (created);
CREATE INDEX photos_shown ON photos (shown);
CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE listing (source TEXT NOT NULL, id TEXT NOT NULL, created TEXT NOT NULL,
    PRIMARY KEY (source, id));
INSERT INTO photos (source, id, created, shown) VALUES
    ('Local', 'a.jpg', '2024-01-01T12:00:00', 1),
    ('Drive', 'f1', '2023-01-01T12:00:00', 0);
INSERT INTO listing VALUES ('Drive', 'f2', '2023-02-01T12:00:00');
INSERT INTO state VALUES ('last_created', '2024-01-01T12:00:00'),
    ('last_position', '1');
PRAGMA user_version = 4;
"""


def old_index(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(V4_SCHEMA)


def objects(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as connection:
        return {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}


def test_index_of_version_4_is_migrated(tmp_path: Path) -> None:
    path = tmp_path / "photos.db"
    old_index(path)

    with PhotoIndex(path) as index:
        assert index.count() == 2
        assert detail_row(index, "a.jpg")[1:] == (
            *(None,) * 5,
            0,
            "2024-01-01T12:00:00",
        )
        assert index.count_unchecked("Local") == 1
        # the sequence goes on from the remembered time of the file
        assert index.next_photo(Selection(sorting=Sorting.ASC)) == Photo(
            "f1", "Drive", datetime(2023, 1, 1, 12)
        )
        assert index.apply_listing("Drive") == 1

    assert {"photos_date", "photos_unchecked"} <= objects(path)
    assert "photos_created" not in objects(path)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)


def test_migration_after_an_older_epiframe_used_the_index(tmp_path: Path) -> None:
    path = tmp_path / "photos.db"
    with PhotoIndex(path) as index:
        index.add_photos([with_details(photo("a.jpg", 0))])
    # an older ePiframe (a rolled back update) adds its index and sets its version
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE INDEX photos_created ON photos (created)")
        connection.execute("PRAGMA user_version = 4")

    with PhotoIndex(path) as index:
        assert index.details(photo("a.jpg", 0)) == DETAILS

    assert "photos_created" not in objects(path)


def test_local_photos_wait_for_their_details(index: PhotoIndex) -> None:
    assert index.has_unchecked("Local")
    assert index.count_unchecked("Local") == 4
    found = index.unchecked("Local", limit=2)
    assert [item.id for _, item in found] == ["c.jpg", "a.jpg"]
    after = index.unchecked("Local", after=found[-1][0])
    assert [item.id for _, item in after] == ["d.jpg", "b.jpg"]
    assert index.details(PHOTOS[0]) is None
    assert not index.has_unchecked("Drive")


def test_set_details(index: PhotoIndex) -> None:
    index.set_details(
        [with_details(PHOTOS[0]), with_details(PHOTOS[1], None), photo("x.jpg", 0)]
    )

    assert index.details(PHOTOS[0]) == DETAILS
    assert index.details(PHOTOS[1]) == Details()  # read, nothing found
    assert index.count_unchecked("Local") == 2
    assert detail_row(index, "c.jpg")[-1] == "2010-06-01T09:00:00"  # the date taken


def test_details_of_a_changed_file_are_not_stored(index: PhotoIndex) -> None:
    index.set_details([with_details(photo("c.jpg", 7))])  # read before a change

    assert index.details(PHOTOS[0]) is None


def test_a_changed_file_is_read_again(index: PhotoIndex) -> None:
    index.set_details([with_details(item) for item in PHOTOS])
    changed = photo("a.jpg", 9)

    index.add_photos([PHOTOS[0], changed])  # c.jpg unchanged
    index.replace_source("Local", [PHOTOS[0], changed, PHOTOS[2]])

    assert index.details(PHOTOS[0]) == DETAILS
    assert index.details(changed) is None
    assert index.count_unchecked("Local") == 1


def test_details_given_with_the_photos(tmp_path: Path) -> None:
    drive = [
        with_details(photo(name, day, "Drive")) for name, day in (("f1", 1), ("f2", 2))
    ]
    with PhotoIndex(tmp_path / "photos.db") as index:
        index.replace_source("Drive", [drive[0]])
        index.add_photos([drive[1]])
        index.stage("Drive", [with_details(photo("f3", 3, "Drive"))])
        index.apply_listing("Drive")

        assert [index.details(item) for item in drive] == [None, None]  # f1, f2 gone
        assert index.details(photo("f3", 3, "Drive")) == DETAILS
        assert not index.has_unchecked("Drive")


def test_given_details_replace_the_stored_ones(index: PhotoIndex) -> None:
    other = Details(TAKEN, 10, 20)

    index.add_photos([with_details(PHOTOS[0])])
    index.replace_source("Local", [PHOTOS[0], with_details(PHOTOS[1]), *PHOTOS[2:]])
    assert index.details(PHOTOS[0]) == DETAILS  # a photo without details keeps them
    assert index.details(PHOTOS[1]) == DETAILS

    # e.g. Drive filled its metadata in later
    index.add_photos([with_details(PHOTOS[0], other)])
    index.replace_source("Local", [PHOTOS[0], with_details(PHOTOS[1], other)])
    assert index.details(PHOTOS[0]) == other
    assert index.details(PHOTOS[1]) == other


def test_same_details_write_nothing(index: PhotoIndex) -> None:
    index.add_photos([with_details(PHOTOS[0])])
    index._connection.execute(
        "CREATE TEMP TRIGGER unchanged BEFORE UPDATE ON photos"
        " BEGIN SELECT RAISE(ABORT, 'photo written'); END"
    )

    index.add_photos([with_details(PHOTOS[0]), PHOTOS[0]])
    index.replace_source("Local", [with_details(PHOTOS[0]), *PHOTOS[1:]])

    assert index.details(PHOTOS[0]) == DETAILS


def test_selection_uses_the_date_taken(index: PhotoIndex) -> None:
    # d.jpg (file of day 3) was taken years before the others
    index.set_details([with_details(PHOTOS[2])])
    ascending = Selection(sorting=Sorting.ASC)

    assert sequence(index, ascending, 2) == ["d.jpg", "a.jpg"]
    # after the oldest it wraps around to the newest
    newest = index.next_photo(Selection(sorting=Sorting.DESC), after=PHOTOS[2])
    assert newest == PHOTOS[0]
    assert index.count(Selection(before=START)) == 1
    assert index.count(Selection(after=TAKEN)) == 3  # strictly after
    assert index._state("last_date") == "2024-01-01T12:00:00"
    assert index._state("last_created") == "2024-01-01T12:00:00"


def test_place_of_a_gone_photo_by_its_date_taken(index: PhotoIndex) -> None:
    gone = with_details(photo("gone.jpg", 9))

    assert index.next_photo(Selection(sorting=Sorting.ASC), after=gone) == PHOTOS[1]
    index.mark_shown(gone, Selection())
    assert index._state("last_date") == "2010-06-01T09:00:00"
    assert index._state("last_created") == "2024-01-10T12:00:00"


def test_details_queries_use_their_indexes(index: PhotoIndex) -> None:
    dated = plan(
        index,
        f"{PhotoIndex._candidates(Selection(after=START))} SELECT * FROM candidates",  # noqa: S608
        {"after": "2024-01-01T00:00:00", "before": None, "limit": None},
    )
    assert "photos_date (date>?)" in dated
    unchecked = plan(
        index,
        "SELECT rowid FROM photos WHERE source = ? AND checked = 0 AND rowid > ?"
        " ORDER BY rowid LIMIT ?",
        ("Local", 0, 10),
    )
    assert "photos_unchecked" in unchecked


def test_has_photos(index: PhotoIndex) -> None:
    assert index.has_photos("Local")
    assert not index.has_photos("Drive")


def test_keep_folders_inside_a_batch(tmp_path: Path) -> None:
    with PhotoIndex(tmp_path / "photos.db") as index:
        index.replace_source("Local", [photo("a/1.jpg", 0), photo("b/2.jpg", 1)])

        with index.batch():
            index.keep_folders("Local", ["a"], rows=1)

        assert index.count() == 1


def test_places(tmp_path: Path) -> None:
    with PhotoIndex(tmp_path / "photos.db") as index:
        assert index.place(50061, 19937, "pl") is None

        index.set_place(50061, 19937, "pl", "Kraków, Polska")
        index.set_place(50061, 19937, "en", "")
        index.set_place(50061, 19937, "pl", "Kraków")

        assert index.place(50061, 19937, "pl") == "Kraków"
        assert index.place(50061, 19937, "en") == ""
        assert index.place(50061, 19938, "pl") is None


@pytest.mark.usefixtures("picking")
def test_selection_of_sources(index: PhotoIndex) -> None:
    index.add_photos([photo("s1", 1, "plugin:stars"), photo("s2", 2, "plugin:stars")])
    stars = Selection(sources=frozenset({"plugin:stars"}))
    others = Selection(excluded=frozenset({"plugin:stars", "plugin:none"}))

    assert index.count(stars) == 2
    assert index.count(others) == len(PHOTOS)
    assert index.count(Selection(sources=frozenset())) == 0
    assert index.next_photo(stars).source == "plugin:stars"  # type: ignore[union-attr]
    for _ in range(10):
        assert index.random_photo(stars).source == "plugin:stars"  # type: ignore[union-attr]
        assert index.random_photo(others).source == "Local"  # type: ignore[union-attr]


def test_shown_between_the_photos(index: PhotoIndex) -> None:
    index.add_photos([photo("s1", 1, "plugin:stars")])
    stars = Selection(sources=frozenset({"plugin:stars"}))
    first = index.next_photo(Selection())
    assert first is not None
    index.mark_shown(first, Selection())

    index.mark_shown(photo("s1", 1, "plugin:stars"), stars, remember=False)

    assert index.last_shown() == first  # the order goes on after the usual photo
    assert index.count(Selection(excluded=frozenset({"Local"}))) == 1
    # its cycle: the only picture was shown, a new cycle starts with the next one
    index.mark_shown(photo("s1", 1, "plugin:stars"), stars, remember=False)
    assert index.random_photo(stars, exclude=first) == photo("s1", 1, "plugin:stars")


def test_photos_of_a_shape(index: PhotoIndex) -> None:
    index.set_details(
        [
            with_details(PHOTOS[0], Details(width=30, height=40)),
            with_details(PHOTOS[1], Details(width=40, height=30)),
            with_details(PHOTOS[2], Details(width=40, height=40)),
        ]
    )

    assert index.count(Selection(portrait=True)) == 1
    assert index.next_photo(Selection(portrait=True)) == PHOTOS[0]
    assert index.next_photo(Selection(portrait=False)) == PHOTOS[1]
    assert index.selects(PHOTOS[0], Selection(portrait=True))
    assert not index.selects(PHOTOS[3], Selection(portrait=False))  # size unknown
