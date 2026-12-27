"""The prefetch queue and the offline pool, a table of the photo index.

The background prefetch (:mod:`epiframe.update.prefetch`) picks the next photos
ahead of their changes and fetches their files into the cache folder; the photo
change shows the first entry (:mod:`epiframe.update.flow`). An entry is:

- ``pending``: picked, its file is being fetched (a left one, e.g. after a power
  cut, is dropped by the next prefetch);
- ``ready``: its file is in the cache (``path``), or it has none (``path`` is
  ``NULL``: a local photo, or a plugin picture made fresh at every change, is
  fetched at its change as before);
- ``shown``: shown, its file is kept for the offline pool (the photos shown again
  while nothing can be fetched; the cycle of the random order is not touched).

The queued photos (pending and ready) are not picked again
(``Selection.unqueued``).
"""

import sqlite3
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from epiframe.photos.model import Photo

MAX_QUEUE = 20  # the largest prefetch_photos

QUEUE_SCHEMA = """
CREATE TABLE IF NOT EXISTS queue (
    entry INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    id TEXT NOT NULL,
    created TEXT NOT NULL,
    state TEXT NOT NULL,
    path TEXT,
    description TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0
);
"""
# a condition of the candidates (SELECT ... FROM photos): not in the queue
UNQUEUED = (
    "NOT EXISTS (SELECT 1 FROM queue WHERE queue.source = photos.source"
    " AND queue.id = photos.id AND queue.state != 'shown')"
)
ENTRY_COLUMNS = "entry, source, id, created, state, path, description, size"
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"
FRAME_KEYS = ("frame_source", "frame_id", "frame_created")  # in the state table


class State(StrEnum):
    PENDING = "pending"
    READY = "ready"
    SHOWN = "shown"


@dataclass(frozen=True)
class Entry:
    """An entry of the queue (or of the pool)."""

    entry: int
    photo: Photo
    state: State
    path: str | None = None  # the cached file (None: fetched at the change)
    description: str = ""  # of Google Drive (the hot word)
    size: int = 0  # bytes of the cached file


def _entry(row: tuple[object, ...]) -> Entry:
    entry, source, photo_id, created, state, path, description, size = row
    photo = Photo(
        str(photo_id), str(source), datetime.strptime(str(created), TIME_FORMAT)
    )
    return Entry(
        int(str(entry)),
        photo,
        State(str(state)),
        None if path is None else str(path),
        str(description),
        int(str(size)),
    )


class QueueTable:
    """The queue methods of :class:`~epiframe.photos.index.PhotoIndex`."""

    _connection: sqlite3.Connection
    _write: Callable[[], AbstractContextManager[object]]  # a write transaction

    def _entries(
        self, condition: str, parameters: Iterable[object] = ()
    ) -> list[Entry]:
        rows = self._connection.execute(
            f"SELECT {ENTRY_COLUMNS} FROM queue WHERE {condition} ORDER BY entry",
            tuple(parameters),
        ).fetchall()
        return [_entry(row) for row in rows]

    def queued(self) -> list[Entry]:
        """The queue (pending and ready entries), the next one first."""
        return self._entries("state != 'shown'")

    def pooled(self) -> list[Entry]:
        """The shown entries with their files, the oldest first."""
        return self._entries("state = 'shown'")

    def cached_size(self) -> int:
        """Bytes of all cached files (queued and pooled)."""
        (size,) = self._connection.execute(
            "SELECT coalesce(sum(size), 0) FROM queue"
        ).fetchone()
        return int(size)

    def cached_paths(self) -> set[str]:
        rows = self._connection.execute(
            "SELECT path FROM queue WHERE path IS NOT NULL"
        ).fetchall()
        return {str(path) for (path,) in rows}

    def enqueue(self, photo: Photo, state: State) -> int:
        """Add ``photo`` at the end of the queue; return its entry."""
        with self._write():
            (entry,) = self._connection.execute(
                "INSERT INTO queue (source, id, created, state) VALUES (?, ?, ?, ?)"
                " RETURNING entry",
                (photo.source, photo.id, photo.created.strftime(TIME_FORMAT), state),
            ).fetchone()
        return int(entry)

    def set_ready(self, entry: int, path: str, description: str, size: int) -> bool:
        """The file of the pending ``entry`` is cached; ``False``: the entry is
        gone (shown or dropped meanwhile)."""
        with self._write():
            row = self._connection.execute(
                "UPDATE queue SET state = 'ready', path = ?, description = ?,"
                " size = ? WHERE entry = ? AND state = 'pending' RETURNING entry",
                (path, description, size, entry),
            ).fetchone()
        return row is not None

    def set_shown(self, entry: int) -> None:
        """Move ``entry`` to the pool (only an entry with a file stays)."""
        with self._write():
            self._connection.execute(
                "UPDATE queue SET state = 'shown' WHERE entry = ? AND path IS NOT NULL",
                (entry,),
            )
            self._connection.execute(
                "DELETE FROM queue WHERE entry = ? AND path IS NULL", (entry,)
            )

    def drop(self, entries: Iterable[int]) -> None:
        """Remove ``entries`` (their files are the caller's)."""
        with self._write():
            self._connection.executemany(
                "DELETE FROM queue WHERE entry = ?", ((entry,) for entry in entries)
            )

    def rotate(self, entry: int) -> int:
        """Make the pooled ``entry`` the newest one (shown again from the pool:
        the pool is shown round, the oldest first); return its new number."""
        with self._write():
            (number,) = self._connection.execute(
                "UPDATE queue SET entry = (SELECT max(entry) + 1 FROM queue)"
                " WHERE entry = ? RETURNING entry",
                (entry,),
            ).fetchone()
        return int(number)

    def on_frame(self) -> Photo | None:
        """The photo shown last by a photo change (from the queue, the pool or
        picked at the change)."""
        rows = dict(
            self._connection.execute(
                "SELECT key, value FROM state WHERE key IN"
                " ('frame_source', 'frame_id', 'frame_created')"
            ).fetchall()
        )
        if len(rows) != len(FRAME_KEYS):
            return None
        return Photo(
            str(rows["frame_id"]),
            str(rows["frame_source"]),
            datetime.strptime(str(rows["frame_created"]), TIME_FORMAT),
        )

    def set_on_frame(self, photo: Photo) -> None:
        values = (photo.source, photo.id, photo.created.strftime(TIME_FORMAT))
        with self._write():
            self._connection.executemany(
                "INSERT INTO state (key, value) VALUES (?, ?)"
                " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                zip(FRAME_KEYS, values, strict=True),
            )
