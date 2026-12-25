"""SQLite index of the photos of all sources (replaces the 1.x pandas list).

The index lives on disk, so memory use doesn't grow with the library (hundreds
of thousands of photos on a Raspberry Pi Zero). Each refresh synchronizes the
sources into it; choosing the next photo is a query.

The natural order of the photos is the order in which they were first found
(the ``rowid``): new photos are appended, existing ones keep their place.

The ``state`` table remembers the last shown photo, so the next run continues
after it (sequential mode) or doesn't repeat it (random mode). In random mode
every photo is shown once before the cycle starts again (the ``shown`` flag).

Besides the time of its file (``created``, a new time = a changed file) a photo
has its details (:class:`~epiframe.photos.model.Details`): the time it was taken,
its upright size and its place, ``checked`` once they are known. Filters and the
sorting use ``date``: the time taken when it is known, else the time of the file.
Local photos are added unchecked and read by the background indexing
(:meth:`PhotoIndex.unchecked`, :meth:`PhotoIndex.set_details`); a changed file is
unchecked again.

A photo found after the first whole scan of its source (``scanned``) is new
(``fresh``) until it is shown: the photo changes may show the new photos first
(:meth:`PhotoIndex.new_photo`). The ``history`` table keeps the photos shown
last (:mod:`epiframe.photos.history`).

The ``broken`` table counts the failed conversions of a photo, so a damaged file is
not tried in every cycle (:meth:`PhotoIndex.converted`, :meth:`PhotoIndex.is_broken`).

Sources keep their own synchronization state (e.g. folder times of the local
source) in ``source_state``. A long listing (the full listing of a Drive tree)
is staged in ``listing`` in small transactions and applied at its end in one
(:meth:`PhotoIndex.stage`, :meth:`PhotoIndex.apply_listing`).

Two processes use the index at the same time (a photo change and the background
indexing of the service): every write is a short transaction, and a connection
waits up to ``BUSY_TIMEOUT`` seconds for the other one's.
"""

import os
import random
import sqlite3
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import datetime, timedelta
from types import TracebackType
from typing import Self

from epiframe.photos.history import HISTORY_SCHEMA, HistoryTable
from epiframe.photos.model import Details, Photo
from epiframe.photos.queue import QUEUE_SCHEMA, UNQUEUED, QueueTable
from epiframe.photos.selection import Selection, Sorting

# 2: index of the shown flag, 3: the listing table, 4: the broken photos,
# 5: the details of the photos and their date, 6: the new photos and the history
SCHEMA_VERSION = 6
# a photo is broken after so many failed conversions; it gets another chance when
# its file (time) changes, or so many days after the last failure
BROKEN_AFTER = 2
BROKEN_DAYS = 30
BUSY_TIMEOUT = 60  # seconds to wait for a write of the other process
# rowids of one transaction of keep_folders (the end of a full local scan)
SWEEP_ROWS = 5000
# RETURNING (3.35) and UPDATE ... FROM (3.33); Raspberry Pi OS Bookworm has 3.40
MINIMAL_SQLITE_VERSION = (3, 35, 0)
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"

# the details of a photo, as columns of the photos and the listing
DETAIL_COLUMNS = {
    "taken": "TEXT",
    "width": "INTEGER",
    "height": "INTEGER",
    "latitude": "REAL",
    "longitude": "REAL",
    "checked": "INTEGER NOT NULL DEFAULT 0",
}
DETAILS = ", ".join(DETAIL_COLUMNS)
DATE_COLUMN = "date TEXT GENERATED ALWAYS AS (coalesce(taken, created)) VIRTUAL"
# found after the first whole scan of its source (a new photo) and not shown yet
FRESH_COLUMN = "fresh INTEGER NOT NULL DEFAULT 0"
_DEFINITIONS = ",\n    ".join(f"{name} {kind}" for name, kind in DETAIL_COLUMNS.items())

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS photos (
    source TEXT NOT NULL,
    id TEXT NOT NULL,
    created TEXT NOT NULL,
    shown INTEGER NOT NULL DEFAULT 0,
    {_DEFINITIONS},
    {DATE_COLUMN},
    {FRESH_COLUMN},
    PRIMARY KEY (source, id)
);
CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS listing (
    source TEXT NOT NULL,
    id TEXT NOT NULL,
    created TEXT NOT NULL,
    {_DEFINITIONS},
    PRIMARY KEY (source, id)
);
CREATE TABLE IF NOT EXISTS source_state (
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (source, key)
);
CREATE TABLE IF NOT EXISTS places (
    latitude INTEGER NOT NULL,
    longitude INTEGER NOT NULL,
    language TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (latitude, longitude, language)
);
CREATE TABLE IF NOT EXISTS broken (
    source TEXT NOT NULL,
    id TEXT NOT NULL,
    created TEXT NOT NULL,
    failures INTEGER NOT NULL,
    failed TEXT NOT NULL,
    PRIMARY KEY (source, id)
);
CREATE TABLE IF NOT EXISTS scanned (
    source TEXT PRIMARY KEY
);
{QUEUE_SCHEMA}{HISTORY_SCHEMA}"""
# after the columns of an older index were added; the unchecked photos of a
# source are found in their own small index
INDEXES = """
CREATE INDEX IF NOT EXISTS photos_date ON photos (date);
CREATE INDEX IF NOT EXISTS photos_shown ON photos (shown);
CREATE INDEX IF NOT EXISTS photos_unchecked ON photos (source) WHERE checked = 0;
CREATE INDEX IF NOT EXISTS photos_fresh ON photos (date) WHERE fresh = 1;
"""

# one more failure; from 1 again when the file has changed since the last one
FAILURE = """
INSERT INTO broken (source, id, created, failures, failed) VALUES (?, ?, ?, 1, ?)
 ON CONFLICT (source, id) DO UPDATE SET
 failures = CASE WHEN created = excluded.created THEN failures ELSE 0 END + 1,
 created = excluded.created, failed = excluded.failed
"""

# photos of the source being synchronized, in found order
INCOMING = f"""
CREATE TEMP TABLE IF NOT EXISTS incoming (
    id TEXT NOT NULL UNIQUE,
    created TEXT NOT NULL,
    {_DEFINITIONS}
)
"""
ROW_MARKS = ", ".join("?" * (2 + len(DETAIL_COLUMNS)))  # id, created, details

# a changed file takes the new details (none: unchecked again); details given
# with the photo (by Drive or a plugin) replace other ones of the same file, e.g.
# filled in by Drive later; a photo given without details keeps the read ones
CHANGED = (
    "{photos}created != {new}created OR ({new}checked AND ({photos}checked = 0 OR "
    + " OR ".join(
        f"{{photos}}{name} IS NOT {{new}}{name}"
        for name in DETAIL_COLUMNS
        if name != "checked"
    )
    + "))"
)
UPSERT = (
    f"INSERT INTO photos (source, id, created, {DETAILS}, fresh)"
    f" VALUES (?, {ROW_MARKS}, ?)"
    " ON CONFLICT (source, id) DO UPDATE SET created = excluded.created, "
    + ", ".join(f"{name} = excluded.{name}" for name in DETAIL_COLUMNS)
    + " WHERE "
    + CHANGED.format(photos="", new="excluded.")
)
SET_DETAILS = (
    "UPDATE photos SET "
    + ", ".join(f"{name} = ?" for name in DETAIL_COLUMNS)
    + " WHERE source = ? AND id = ? AND created = ?"
)

# candidates: the selected photos with their order key (rowid); a limit is
# applied in the natural order, before sorting (1.x behaviour). Only the needed
# conditions are added, so the date filter can use the "date" index.
SELECT_CANDIDATES = (
    "SELECT rowid AS position, source, id, created, date, shown, fresh, checked"
    " FROM photos"
)
AFTER = "date > :after"
BEFORE = "date < :before"
LIMIT = " ORDER BY rowid LIMIT :limit"

# order of each sorting and the matching "comes after" condition (row values)
ORDER = {
    Sorting.NONE: ("position", "position > :last_position"),
    Sorting.ASC: (
        "date, position",
        "(date, position) > (:last_date, :last_position)",
    ),
    Sorting.DESC: (
        "date DESC, position DESC",
        "(date, position) < (:last_date, :last_position)",
    ),
}

COLUMNS = "source, id, created"
# a random place among the candidates matching the conditions: random() without
# its sign bit (abs() overflows on the smallest value) modulo their number; a
# random offset instead of ORDER BY random(), which reads and sorts every row
RANDOM_OFFSET = (
    "(SELECT (random() & 9223372036854775807) % max(COUNT(*), 1)"
    " FROM candidates WHERE {conditions})"
)
# tries of a random rowid before the pick by a random offset (each try is one
# index lookup; they fail mostly when few photos match: few unshown, a filter)
PROBES = 64
# the skipped photo by its rowid (in every index: the pick reads only the index)
SKIP = "position IS NOT :skip"
# the shapes of the photos (the size known: the upright photo)
PORTRAIT = "height > width"
LANDSCAPE = "width > height"
MAX_ROWID = 2**63 - 1
# picks drawn again when a random photo is of the series of the previous one
SERIES_TRIES = 5
# a new photo: fresh and taken since :since; of the sources whose details are
# read later (local photos: the background indexing) only once they are read
NEW = "fresh = 1 AND date > :since"
UNREAD = "(checked = 1 OR source NOT IN ({marks}))"


def _format(value: datetime | None) -> str | None:
    return value.strftime(TIME_FORMAT) if value else None


def _parse(value: str) -> datetime:
    return datetime.strptime(value, TIME_FORMAT)


def _photo(row: tuple[str, str, str]) -> Photo:
    source, photo_id, created = row
    return Photo(photo_id, source, _parse(created))


def _date(photo: Photo) -> str | None:
    """The ``date`` of ``photo``: the time taken when it is known."""
    taken = photo.details.taken if photo.details else None
    return _format(taken or photo.created)


def _detail_values(details: Details | None) -> tuple[object, ...]:
    """The detail columns (``checked`` last) of ``details``."""
    if details is None:
        return (None,) * (len(DETAIL_COLUMNS) - 1) + (0,)
    return (
        _format(details.taken),
        details.width,
        details.height,
        details.latitude,
        details.longitude,
        1,
    )


def _details(
    row: tuple[str | None, int | None, int | None, float | None, float | None],
) -> Details:
    taken, width, height, latitude, longitude = row
    return Details(_parse(taken) if taken else None, width, height, latitude, longitude)


def _named(prefix: str, sources: Iterable[str]) -> dict[str, str]:
    """The parameters of the ``sources`` (sorted: the same names every time)."""
    return {f"{prefix}{number}": name for number, name in enumerate(sorted(sources))}


def _marks(prefix: str, sources: Iterable[str]) -> str:
    return ", ".join(f":{name}" for name in _named(prefix, sources))


def _source_conditions(selection: Selection) -> list[str]:
    """The conditions of the sources of the selection (none: all of them), of
    the queue and of the shape."""
    conditions = {
        f"source IN ({_marks('source', selection.sources or ())})": (
            selection.sources is not None
        ),
        f"source NOT IN ({_marks('excluded', selection.excluded)})": bool(
            selection.excluded
        ),
        UNQUEUED: selection.unqueued,
        PORTRAIT: selection.portrait is True,
        LANDSCAPE: selection.portrait is False,
    }
    return [condition for condition, needed in conditions.items() if needed]


def _unshown(selection: Selection) -> str:
    """The "not shown" condition: with dates, ``+shown`` keeps SQLite on the
    index of the dates (a year of photos) instead of the one of the flag (every
    unshown photo of the library)."""
    dated = selection.after is not None or selection.before is not None
    return "+shown = 0" if dated else "shown = 0"


def _new_condition(unread: Collection[str]) -> str:
    """The condition of a new photo (:data:`NEW`, the ``unread`` sources)."""
    if not unread:
        return NEW
    return f"{NEW} AND {UNREAD.format(marks=_marks('unread', unread))}"


def _new_parameters(since: datetime, unread: Collection[str]) -> dict[str, object]:
    return {"since": _format(since), **_named("unread", unread)}


def check_sqlite_version(version: tuple[int, int, int] | None = None) -> None:
    """Raise ``RuntimeError`` if the SQLite library is too old for the index."""
    version = version or sqlite3.sqlite_version_info
    if version < MINIMAL_SQLITE_VERSION:
        found = ".".join(map(str, version))
        needed = ".".join(map(str, MINIMAL_SQLITE_VERSION))
        raise RuntimeError(
            f"SQLite {needed} or newer is needed for the photo index, found {found}"
            " (Raspberry Pi OS Bookworm or newer is required)!"
        )


def _prefix_end(prefix: str) -> str:
    """Smallest string greater than every string starting with ``prefix``."""
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


def _row(photo: Photo) -> tuple[object, ...]:
    """Id, created and the detail columns of ``photo``."""
    return photo.id, _format(photo.created), *_detail_values(photo.details)


def _rows(source: str, photos: Iterable[Photo]) -> Iterator[tuple[object, ...]]:
    for photo in photos:
        if photo.source != source:
            raise ValueError(f"Photo {photo.id!r} is not from source {source!r}!")
        yield _row(photo)


class PhotoIndex(QueueTable, HistoryTable):
    """Photo index stored in the SQLite database at ``path``."""

    def __init__(
        self, path: str | os.PathLike[str], randomness: random.Random | None = None
    ) -> None:
        check_sqlite_version()
        self._random = randomness or random.Random()  # noqa: S311 (not security)
        self._connection = sqlite3.connect(path, timeout=BUSY_TIMEOUT)
        self._in_batch = False
        self._connection.executescript(SCHEMA)
        # setting it writes the file even when it is the same (the SD card: the
        # service opens the index every minute)
        (version,) = self._connection.execute("PRAGMA user_version").fetchone()
        if version < SCHEMA_VERSION:
            self._migrate()
        self._connection.executescript(INDEXES)
        if version != SCHEMA_VERSION:
            self._connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _migrate(self) -> None:
        """Add the columns an older index lacks (each one checked: an older
        ePiframe may have used the index after a newer one, e.g. after a failed
        update was rolled back) and drop what isn't used anymore."""
        details = [f"{name} {kind}" for name, kind in DETAIL_COLUMNS.items()]
        with self._connection:
            added = self._add_columns("photos", [*details, DATE_COLUMN, FRESH_COLUMN])
            self._add_columns("listing", details)
            self._connection.execute("DROP INDEX IF EXISTS photos_created")
            if "fresh" in added:  # the photos of the index were scanned
                self._connection.execute(
                    "INSERT OR IGNORE INTO scanned (source)"
                    " SELECT DISTINCT source FROM photos"
                )

    def _add_columns(self, table: str, definitions: list[str]) -> set[str]:
        """Add the columns of ``definitions`` that ``table`` lacks; return
        their names."""
        rows = self._connection.execute(f"PRAGMA table_xinfo({table})")
        columns = {row[1] for row in rows}
        added = set()
        for definition in definitions:
            name = definition.split()[0]
            if name not in columns:
                self._connection.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")
                added.add(name)
        return added

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    @contextmanager
    def batch(self) -> Iterator[None]:
        """Run all writes inside the block in one transaction (one disk sync).

        On an exception nothing of the block is written.
        """
        with self._connection:
            self._in_batch = True
            try:
                yield
            finally:
                self._in_batch = False

    def _write(self) -> AbstractContextManager[object]:
        """Transaction of one write (or nothing inside a ``batch``)."""
        return nullcontext() if self._in_batch else self._connection

    # ------------------------------------------------------------------ sources

    def replace_source(self, source: str, photos: Iterable[Photo]) -> int:
        """Make ``photos`` the content of ``source``; return their number.

        Photos already in the index keep their place and ``shown`` flag; photos of
        the source that are not in ``photos`` anymore are removed. Only changes
        are written (an unchanged library doesn't wear the SD card).
        """
        with self._write():
            self._connection.execute(INCOMING)
            self._connection.execute("DELETE FROM incoming")
            self._connection.executemany(
                f"INSERT OR REPLACE INTO incoming (id, created, {DETAILS})"
                f" VALUES ({ROW_MARKS})",
                _rows(source, photos),
            )
            self._replace_from_incoming(source)
            self._connection.execute("DELETE FROM incoming")
        return self.count_source(source)

    def _scanned(self, source: str) -> bool:
        """Whether a whole scan of ``source`` ended (its new photos are new)."""
        row = self._connection.execute(
            "SELECT 1 FROM scanned WHERE source = ?", (source,)
        ).fetchone()
        return row is not None

    def _scan_ended(self, source: str) -> None:
        """A whole scan of ``source`` ended (inside a write)."""
        self._connection.execute(
            "INSERT OR IGNORE INTO scanned (source) VALUES (?)", (source,)
        )

    def _replace_from_incoming(self, source: str) -> None:
        """Make the rows of ``incoming`` (in found order) the photos of
        ``source``; only changes are written."""
        fresh = int(self._scanned(source))
        for statement in (
            "DELETE FROM photos WHERE source = :source"
            " AND id NOT IN (SELECT id FROM incoming)",
            "UPDATE photos SET created = incoming.created, "
            + ", ".join(f"{name} = incoming.{name}" for name in DETAIL_COLUMNS)
            + " FROM incoming WHERE photos.source = :source"
            " AND photos.id = incoming.id AND ("
            + CHANGED.format(photos="photos.", new="incoming.")
            + ")",
            f"INSERT INTO photos (source, id, created, {DETAILS}, fresh)"
            f" SELECT :source, id, created, {DETAILS}, :fresh FROM incoming"
            " WHERE true ORDER BY rowid ON CONFLICT (source, id) DO NOTHING",
        ):
            self._connection.execute(statement, {"source": source, "fresh": fresh})
        self._scan_ended(source)

    # ------------------------------------------------------------------ listing

    def stage(self, source: str, photos: Iterable[Photo]) -> None:
        """Add ``photos`` to the staged listing of ``source`` (see
        :meth:`apply_listing`)."""
        with self._write():
            self._connection.executemany(
                f"INSERT OR REPLACE INTO listing (source, id, created, {DETAILS})"
                f" VALUES (?, {ROW_MARKS})",
                ((source, *row) for row in _rows(source, photos)),
            )

    def has_listing(self, source: str) -> bool:
        """Whether the staged listing of ``source`` has a photo."""
        (found,) = self._connection.execute(
            "SELECT EXISTS (SELECT 1 FROM listing WHERE source = ?)", (source,)
        ).fetchone()
        return bool(found)

    def clear_listing(self, source: str) -> None:
        with self._write():
            self._connection.execute("DELETE FROM listing WHERE source = ?", (source,))

    def apply_listing(self, source: str) -> int:
        """Make the staged listing the content of ``source`` (as
        :meth:`replace_source`) and clear it; return the number of photos."""
        with self._write():
            self._connection.execute(INCOMING)
            self._connection.execute("DELETE FROM incoming")
            self._connection.execute(
                f"INSERT INTO incoming (id, created, {DETAILS})"
                f" SELECT id, created, {DETAILS} FROM listing"
                " WHERE source = ? ORDER BY rowid",
                (source,),
            )
            self._replace_from_incoming(source)
            self._connection.execute("DELETE FROM incoming")
            self.clear_listing(source)
        return self.count_source(source)

    def add_photos(self, photos: Iterable[Photo]) -> None:
        """Add new photos (appended) and update the time of known ones; a photo
        added after the first whole scan of its source is new."""
        scanned: dict[str, bool] = {}
        with self._write():
            self._connection.executemany(
                UPSERT,
                (
                    (photo.source, *_row(photo), self._fresh(photo.source, scanned))
                    for photo in photos
                ),
            )

    def _fresh(self, source: str, scanned: dict[str, bool]) -> int:
        """The ``fresh`` value of a photo added to ``source`` (``scanned``: the
        sources looked up so far)."""
        if source not in scanned:
            scanned[source] = self._scanned(source)
        return int(scanned[source])

    def remove_photos(self, source: str, ids: Iterable[str]) -> None:
        with self._write():
            self._connection.executemany(
                "DELETE FROM photos WHERE source = ? AND id = ?",
                ((source, photo_id) for photo_id in ids),
            )

    def child_ids(self, source: str, prefix: str) -> set[str]:
        """Ids that start with ``prefix`` and have no ``/`` after it.

        With ``prefix`` = ``"<folder>/"`` these are the files directly in a folder.
        The range condition uses the primary key index.
        """
        rows = self._connection.execute(
            "SELECT id FROM photos WHERE source = :source"
            " AND id >= :prefix AND id < :end"
            " AND instr(substr(id, length(:prefix) + 1), '/') = 0",
            {"source": source, "prefix": prefix, "end": _prefix_end(prefix)},
        )
        return {photo_id for (photo_id,) in rows}

    def keep_folders(
        self, source: str, folders: Iterable[str], rows: int = SWEEP_ROWS
    ) -> None:
        """Remove the photos of ``source`` (ids are paths) that are not directly
        in one of ``folders``.

        The folder of an id is cut in SQL: ``rtrim(id, <id without "/">)``
        strips the characters after the last ``/``. It reads every photo, so it
        goes through ``rows`` rowids per transaction: the other process can
        write in between (it would wait for one long transaction).
        """
        self._connection.execute(
            "CREATE TEMP TABLE IF NOT EXISTS kept (folder TEXT PRIMARY KEY)"
        )
        with self._write():  # the temporary database: no lock of the index
            self._connection.execute("DELETE FROM kept")
            self._connection.executemany(
                "INSERT OR IGNORE INTO kept (folder) VALUES (?)",
                ((folder.rstrip("/") + "/",) for folder in folders),
            )
        low, high = self._connection.execute(
            "SELECT (SELECT min(rowid) FROM photos), (SELECT max(rowid) FROM photos)"
        ).fetchone()
        for start in range(low or 0, (high or -1) + 1, rows):
            with self._write():
                self._connection.execute(
                    "DELETE FROM photos WHERE rowid BETWEEN ? AND ? AND source = ?"
                    " AND rtrim(id, replace(id, '/', '')) NOT IN"
                    " (SELECT folder FROM kept)",
                    (start, start + rows - 1, source),
                )
        with self._write():
            self._connection.execute("DELETE FROM kept")
            self._scan_ended(source)

    def source_state(self, source: str) -> dict[str, str]:
        """Synchronization state stored by ``source``."""
        rows = self._connection.execute(
            "SELECT key, value FROM source_state WHERE source = ?", (source,)
        )
        return dict(rows.fetchall())

    def set_source_state(self, source: str, values: Mapping[str, str]) -> None:
        with self._write():
            # an unchanged value is not written again (the SD card)
            self._connection.executemany(
                "INSERT INTO source_state (source, key, value) VALUES (?, ?, ?)"
                " ON CONFLICT (source, key) DO UPDATE SET value = excluded.value"
                " WHERE value != excluded.value",
                ((source, key, value) for key, value in values.items()),
            )

    def remove_source_state(self, source: str, keys: Iterable[str]) -> None:
        with self._write():
            self._connection.executemany(
                "DELETE FROM source_state WHERE source = ? AND key = ?",
                ((source, key) for key in keys),
            )

    def keep_sources(self, sources: Collection[str]) -> None:
        """Remove the photos of all sources except ``sources`` (disabled ones)."""
        marks = ", ".join("?" * len(sources))
        with self._write():
            for table in ("photos", "source_state", "listing", "scanned"):
                self._connection.execute(
                    f"DELETE FROM {table} WHERE source NOT IN ({marks})",
                    tuple(sources),
                )

    # ------------------------------------------------------------------ details

    def unchecked(
        self, source: str, after: int = 0, limit: int = 100
    ) -> list[tuple[int, Photo]]:
        """Up to ``limit`` photos of ``source`` without details, after the place
        (rowid) ``after``, with their places, in found order."""
        rows = self._connection.execute(
            "SELECT rowid, source, id, created FROM photos"
            " WHERE source = ? AND checked = 0 AND rowid > ? ORDER BY rowid LIMIT ?",
            (source, after, limit),
        )
        return [(int(position), _photo(row)) for position, *row in rows]

    def has_unchecked(self, source: str) -> bool:
        (found,) = self._connection.execute(
            "SELECT EXISTS (SELECT 1 FROM photos WHERE source = ? AND checked = 0)",
            (source,),
        ).fetchone()
        return bool(found)

    def count_unchecked(self, source: str) -> int:
        (count,) = self._connection.execute(
            "SELECT COUNT(*) FROM photos WHERE source = ? AND checked = 0", (source,)
        ).fetchone()
        return int(count)

    def set_details(self, photos: Iterable[Photo]) -> None:
        """Store the details of ``photos`` (``None``: nothing found, checked all
        the same); a photo whose file changed in the meantime stays unchecked."""
        with self._write():
            self._connection.executemany(
                SET_DETAILS,
                (
                    (
                        *_detail_values(photo.details or Details()),
                        photo.source,
                        photo.id,
                        _format(photo.created),
                    )
                    for photo in photos
                ),
            )

    def details(self, photo: Photo) -> Details | None:
        """The details of ``photo`` (``None``: not known yet or not indexed)."""
        row = self._connection.execute(
            "SELECT taken, width, height, latitude, longitude FROM photos"
            " WHERE source = ? AND id = ? AND checked = 1",
            (photo.source, photo.id),
        ).fetchone()
        return _details(row) if row else None

    # ------------------------------------------------------------------ places

    def place(self, latitude: int, longitude: int, language: str) -> str | None:
        """The kept name of a place (``None``: not looked up yet); the position
        is rounded by the caller (:mod:`epiframe.photos.places`)."""
        row = self._connection.execute(
            "SELECT name FROM places WHERE latitude = ? AND longitude = ?"
            " AND language = ?",
            (latitude, longitude, language),
        ).fetchone()
        return str(row[0]) if row else None

    def set_place(
        self, latitude: int, longitude: int, language: str, name: str
    ) -> None:
        with self._write():
            self._connection.execute(
                "INSERT OR REPLACE INTO places (latitude, longitude, language, name)"
                " VALUES (?, ?, ?, ?)",
                (latitude, longitude, language, name),
            )

    def has_photos(self, source: str) -> bool:
        """Whether ``source`` has a photo (cheap: :meth:`count_source` reads all)."""
        (found,) = self._connection.execute(
            "SELECT EXISTS (SELECT 1 FROM photos WHERE source = ?)", (source,)
        ).fetchone()
        return bool(found)

    def count_source(self, source: str) -> int:
        (count,) = self._connection.execute(
            "SELECT COUNT(*) FROM photos WHERE source = ?", (source,)
        ).fetchone()
        return int(count)

    # ---------------------------------------------------------------- selection

    @staticmethod
    def _parameters(selection: Selection) -> dict[str, object]:
        sources = _named("source", selection.sources or ())
        return {
            "after": _format(selection.after),
            "before": _format(selection.before),
            "limit": selection.limit,
            **sources,
            **_named("excluded", selection.excluded),
        }

    @staticmethod
    def _candidates(selection: Selection) -> str:
        """``WITH candidates AS (...)`` clause of the selection."""
        conditions = [
            condition
            for condition, value in (
                (AFTER, selection.after),
                (BEFORE, selection.before),
            )
            if value is not None
        ]
        conditions += _source_conditions(selection)
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        limit = LIMIT if selection.limit is not None else ""
        return f"WITH candidates AS ({SELECT_CANDIDATES}{where}{limit})"

    def count(self, selection: Selection | None = None) -> int:
        """Number of photos (of the selection, or all)."""
        selection = selection or Selection()
        (count,) = self._connection.execute(
            f"{self._candidates(selection)} SELECT COUNT(*) FROM candidates",
            self._parameters(selection),
        ).fetchone()
        return int(count)

    def selects(self, photo: Photo, selection: Selection) -> bool:
        """Whether ``photo`` (this version of its file) is one of the selection."""
        parameters = self._parameters(selection) | {
            "photo_source": photo.source,
            "photo_id": photo.id,
            "photo_created": _format(photo.created),
        }
        row = self._connection.execute(
            f"{self._candidates(selection)} SELECT 1 FROM candidates"
            " WHERE source = :photo_source AND id = :photo_id"
            " AND created = :photo_created",
            parameters,
        ).fetchone()
        return row is not None

    def next_photo(
        self, selection: Selection, after: Photo | None = None
    ) -> Photo | None:
        """Return the photo that follows ``after`` (default: the last shown one).

        The order is the selection's sorting; after the last photo it starts over.
        A photo that is not in the index anymore is followed by the photo after
        its old place.
        """
        order, comes_after = ORDER[selection.sorting]
        position = self._position(after)
        if position["last_position"] is None:
            # unknown place: everything created at the same time comes after it
            position["last_position"] = (
                MAX_ROWID if selection.sorting == Sorting.DESC else -1
            )
        parameters = self._parameters(selection) | position
        query = f"{self._candidates(selection)} SELECT {COLUMNS} FROM candidates"
        row = (
            self._connection.execute(
                f"{query} WHERE {comes_after} ORDER BY {order} LIMIT 1", parameters
            ).fetchone()
            or self._connection.execute(
                f"{query} ORDER BY {order} LIMIT 1", parameters
            ).fetchone()
        )
        return _photo(row) if row else None

    def _position(self, photo: Photo | None) -> dict[str, object]:
        """Order key of ``photo`` (or of the last shown photo)."""
        if photo is not None:
            row = self._connection.execute(
                "SELECT date, rowid FROM photos WHERE source = ? AND id = ?",
                (photo.source, photo.id),
            ).fetchone()
            date, position = row or (_date(photo), None)
        else:
            # an index of an older version remembered the time of the file
            date = self._state("last_date") or self._state("last_created")
            position = self._state("last_position")
        return {"last_date": date, "last_position": position}

    def random_photo(
        self,
        selection: Selection,
        exclude: Photo | None = None,
        apart: timedelta | None = None,
    ) -> Photo | None:
        """Return a random photo not shown in this cycle.

        ``exclude`` (default: the photo on the frame, else the last shown one) is
        not picked again unless it is the only one. When all photos were shown,
        any photo can be picked (``mark_shown`` then starts a new cycle).
        ``apart``: a photo taken closer than that to ``exclude`` (its series) is
        drawn again, up to :data:`SERIES_TRIES` times (then it is kept).
        """
        excluded = exclude if exclude is not None else self.on_frame()
        excluded = excluded or self.last_shown()
        taken = self._taken(excluded) if apart else None
        return self._apart(selection, self._rowid(excluded), taken, apart)

    def _apart(
        self,
        selection: Selection,
        skipped: int | None,
        taken: datetime | None,
        apart: timedelta | None,
    ) -> Photo | None:
        """A random photo not taken within ``apart`` of ``taken``, if one is drawn
        in :data:`SERIES_TRIES` more tries."""
        photo = self._random_pick(selection, skipped)
        for _ in range(SERIES_TRIES if taken else 0):
            if photo is None or not self._near(photo, taken, apart):
                break
            photo = self._random_pick(selection, skipped)
        return photo

    def _random_pick(self, selection: Selection, skipped: int | None) -> Photo | None:
        for unshown_only in (True, False):
            for skip in (skipped, None):
                row = self._random_row(selection, unshown_only, skip)
                if row:
                    return _photo(row)
        return None

    def _taken(self, photo: Photo | None) -> datetime | None:
        """The time ``photo`` was taken (``None``: unknown, not in the index)."""
        if photo is None:
            return None
        row = self._connection.execute(
            "SELECT taken FROM photos WHERE source = ? AND id = ?",
            (photo.source, photo.id),
        ).fetchone()
        return _parse(row[0]) if row and row[0] else None

    def _near(
        self, photo: Photo, taken: datetime | None, apart: timedelta | None
    ) -> bool:
        """Whether ``photo`` was taken less than ``apart`` from ``taken``."""
        other = self._taken(photo)
        if other is None or taken is None or apart is None:
            return False
        return abs(other - taken) < apart

    def new_photo(
        self,
        selection: Selection,
        since: datetime,
        unread: Collection[str] = (),
        exclude: Photo | None = None,
    ) -> Photo | None:
        """The first found new photo of the selection taken after ``since``,
        except ``exclude``; the photos of the ``unread`` sources only once their
        details are read (a time taken in the past makes an old photo of them)."""
        parameters = (
            self._parameters(selection)
            | _new_parameters(since, unread)
            | {"skip": self._rowid(exclude)}
        )
        row = self._connection.execute(
            f"{self._candidates(selection)} SELECT {COLUMNS} FROM candidates"
            f" WHERE {_new_condition(unread)} AND {SKIP} ORDER BY position LIMIT 1",
            parameters,
        ).fetchone()
        return _photo(row) if row else None

    def is_shown(self, photo: Photo) -> bool:
        """Whether ``photo`` was shown in this random cycle."""
        row = self._connection.execute(
            "SELECT shown FROM photos WHERE source = ? AND id = ?",
            (photo.source, photo.id),
        ).fetchone()
        return bool(row and row[0])

    def is_new(
        self, photo: Photo, since: datetime, unread: Collection[str] = ()
    ) -> bool:
        """Whether ``photo`` is a new photo for :meth:`new_photo`."""
        parameters = _new_parameters(since, unread) | {
            "photo_source": photo.source,
            "photo_id": photo.id,
        }
        row = self._connection.execute(
            f"SELECT 1 FROM photos WHERE source = :photo_source AND id = :photo_id"
            f" AND {_new_condition(unread)}",
            parameters,
        ).fetchone()
        return row is not None

    def _rowid(self, photo: Photo | None) -> int | None:
        """The rowid of ``photo`` (``None``: no photo or not in the index)."""
        if photo is None:
            return None
        row = self._connection.execute(
            "SELECT rowid FROM photos WHERE source = ? AND id = ?",
            (photo.source, photo.id),
        ).fetchone()
        return int(row[0]) if row else None

    def _random_row(
        self, selection: Selection, unshown_only: bool, skip: int | None
    ) -> tuple[str, str, str] | None:
        """A uniformly random candidate, except the one with the rowid ``skip``.

        First a few random rowids are tried (a hit is uniform: every candidate
        has the same chance per try); then a random offset among the candidates
        (one statement: one snapshot of the index for the count and the pick;
        no ORDER BY: any fixed order of the rows gives the same chances, and
        sorting would need a temporary tree).
        """
        conditions = " AND ".join(
            [_unshown(selection), SKIP] if unshown_only else [SKIP]
        )
        query = (
            f"{self._candidates(selection)} SELECT {COLUMNS} FROM candidates"
            f" WHERE {conditions}"
        )
        parameters = self._parameters(selection) | {"skip": skip}
        row: tuple[str, str, str] | None = self._probe(query, parameters, selection)
        if row is None:
            offset = RANDOM_OFFSET.format(conditions=conditions)
            row = self._connection.execute(
                f"{query} LIMIT 1 OFFSET {offset}", parameters
            ).fetchone()
        return row

    def _probe(
        self, query: str, parameters: dict[str, object], selection: Selection
    ) -> tuple[str, str, str] | None:
        """The candidate at one of ``PROBES`` random rowids (none with a limit:
        its candidates are a materialized list, not a rowid lookup)."""
        # separate subqueries: SQLite reads min/max(rowid) from the tree only
        # when each is alone in its query (together: a scan of the table)
        low, high = self._connection.execute(
            "SELECT (SELECT min(rowid) FROM photos), (SELECT max(rowid) FROM photos)"
        ).fetchone()
        if low is None or selection.limit is not None:
            return None
        for _ in range(PROBES):
            probe = parameters | {"probe": self._random.randint(low, high)}
            row: tuple[str, str, str] | None = self._connection.execute(
                f"{query} AND position = :probe", probe
            ).fetchone()
            if row:
                return row
        return None

    # -------------------------------------------------------------------- state

    def mark_shown(
        self, photo: Photo, selection: Selection, *, remember: bool = True
    ) -> None:
        """Remember ``photo`` as the last shown one and flag it as shown.

        When no photo of the selection is unshown (``random_photo`` had to pick a
        shown one), a new random cycle starts: the flags of the selection are
        cleared first. ``remember=False``: only flagged, the last shown photo
        stays (a picture between the photos, a new photo shown first: the order
        goes on after it). A new photo isn't new anymore.
        """
        parameters = self._parameters(selection)
        candidates = self._candidates(selection)
        with self._write():
            # EXISTS stops at the first unshown photo (COUNT read them all)
            (unshown,) = self._connection.execute(
                f"{candidates} SELECT EXISTS"
                " (SELECT 1 FROM candidates WHERE shown = 0)",
                parameters,
            ).fetchone()
            if not unshown:
                self._connection.execute(
                    f"{candidates} UPDATE photos SET shown = 0"
                    " WHERE rowid IN (SELECT position FROM candidates)",
                    parameters,
                )
            row = self._connection.execute(
                "UPDATE photos SET shown = 1, fresh = 0 WHERE source = ? AND id = ?"
                " RETURNING created, date, rowid",
                (photo.source, photo.id),
            ).fetchone()
            if not remember:
                return
            created, date, position = row or (
                _format(photo.created),
                _date(photo),
                None,
            )
            self._set_state(
                last_source=photo.source,
                last_id=photo.id,
                last_created=created,
                last_date=date,
                last_position=str(position) if position is not None else None,
            )

    def converted(
        self, photo: Photo, failed: Iterable[Photo], now: datetime | None = None
    ) -> None:
        """Count a failed conversion for the ``failed`` photos (the settings are
        right: ``photo`` was converted)."""
        now = now or datetime.now()
        with self._write():
            # no row, no write (the SD card)
            self._connection.execute(
                "DELETE FROM broken WHERE (source = ? AND id = ?) OR failed < ?",
                (photo.source, photo.id, _format(now - timedelta(days=BROKEN_DAYS))),
            )
            self._connection.executemany(
                FAILURE,
                (
                    (item.source, item.id, _format(item.created), _format(now))
                    for item in failed
                ),
            )

    def is_broken(self, photo: Photo, now: datetime | None = None) -> bool:
        """Whether the conversion of ``photo`` failed every time, the last
        :data:`BROKEN_AFTER` at least."""
        since = (now or datetime.now()) - timedelta(days=BROKEN_DAYS)
        row = self._connection.execute(
            "SELECT 1 FROM broken WHERE source = ? AND id = ? AND created = ?"
            " AND failures >= ? AND failed >= ?",
            (
                photo.source,
                photo.id,
                _format(photo.created),
                BROKEN_AFTER,
                _format(since),
            ),
        ).fetchone()
        return row is not None

    def last_shown(self) -> Photo | None:
        """The photo remembered by ``mark_shown`` (it may be gone from the index)."""
        source, photo_id, created = (
            self._state(key) for key in ("last_source", "last_id", "last_created")
        )
        if source is None or photo_id is None or created is None:
            return None
        return _photo((source, photo_id, created))

    def _state(self, key: str) -> str | None:
        row = self._connection.execute(
            "SELECT value FROM state WHERE key = ?", (key,)
        ).fetchone()
        return str(row[0]) if row else None

    def _set_state(self, **values: str | None) -> None:
        for key, value in values.items():
            if value is None:
                self._connection.execute("DELETE FROM state WHERE key = ?", (key,))
            else:
                self._connection.execute(
                    "INSERT INTO state (key, value) VALUES (?, ?)"
                    " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
