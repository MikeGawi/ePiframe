"""The photos shown last, a table of the photo index (the previous photo).

Every photo change adds the photo it shows (:meth:`HistoryTable.add_history`);
the last :data:`HISTORY` are kept. Going back (``previous`` command) shows the
one before the photo on the frame, and each further step one more back
(:meth:`HistoryTable.previous`, the place in ``state``); a usual photo change
goes on with its order and puts the place back at the end. Photos gone from
the index (removed from their source) are passed over.
"""

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime

from epiframe.photos.model import Photo

HISTORY = 20  # the shown photos kept
BACK_KEY = "history_back"  # in the state table: the entry shown by going back
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"

HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS history (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    id TEXT NOT NULL,
    created TEXT NOT NULL
);
"""
# the entry before :place whose photo is in the index and is not :source/:id;
# the photo as the index knows it now (its file may have changed)
PREVIOUS = """
SELECT history.number, photos.source, photos.id, photos.created FROM history
 JOIN photos ON photos.source = history.source AND photos.id = history.id
 WHERE history.number < :place
 AND NOT (history.source IS :source AND history.id IS :id)
 ORDER BY history.number DESC LIMIT 1
"""


class HistoryTable:
    """The history methods of :class:`~epiframe.photos.index.PhotoIndex`."""

    _connection: sqlite3.Connection
    _write: Callable[[], AbstractContextManager[object]]  # a write transaction

    def add_history(self, photo: Photo) -> None:
        """``photo`` is shown by a photo change: the last one of the history."""
        with self._write():
            self._connection.execute(
                "INSERT INTO history (source, id, created) VALUES (?, ?, ?)",
                (photo.source, photo.id, photo.created.strftime(TIME_FORMAT)),
            )
            self._connection.execute(
                "DELETE FROM history WHERE number <= (SELECT max(number) FROM"
                " history) - ?",
                (HISTORY,),
            )
            self._connection.execute("DELETE FROM state WHERE key = ?", (BACK_KEY,))

    def previous(self, on_frame: Photo | None) -> tuple[int, Photo] | None:
        """The entry to go back to and its photo (``None``: none), from the place
        of the last step back or from the end; never ``on_frame``."""
        row = self._connection.execute(
            "SELECT value FROM state WHERE key = ?", (BACK_KEY,)
        ).fetchone()
        place = int(row[0]) if row else self._last_number()
        found = self._connection.execute(
            PREVIOUS,
            {
                "place": place,
                "source": on_frame.source if on_frame else None,
                "id": on_frame.id if on_frame else None,
            },
        ).fetchone()
        if found is None:
            return None
        number, source, photo_id, created = found
        photo = Photo(
            str(photo_id), str(source), datetime.strptime(str(created), TIME_FORMAT)
        )
        return int(number), photo

    def _last_number(self) -> int:
        (number,) = self._connection.execute(
            "SELECT coalesce(max(number), 0) FROM history"
        ).fetchone()
        return int(number)

    def went_back(self, number: int) -> None:
        """The entry ``number`` is shown by going back: the next step goes on
        from it."""
        with self._write():
            self._connection.execute(
                "INSERT INTO state (key, value) VALUES (?, ?)"
                " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (BACK_KEY, str(number)),
            )
