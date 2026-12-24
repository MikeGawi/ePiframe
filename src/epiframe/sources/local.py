"""Local photo source: a folder (optionally with subfolders) on the frame.

Scanning hundreds of thousands of files on a Raspberry Pi Zero is slow, mostly
because of one ``stat`` call per file. The scan is therefore incremental: a
folder's modification time changes when files or folders are added to it,
removed from it or renamed in it, so the known folders (their times are kept in
the photo index, ``source_state``) are only asked for their time, and just the
changed ones are read; new folders show up in them and are read whole. A known
folder that can't be found anymore is gone, with its photos.

A full scan (every file) is done on the first run, when the scan settings
change, and once every ``FULL_SCAN_INTERVAL`` as a safety net: it catches photos
edited in place and file systems that don't update folder times. It takes
minutes for a big library on a Raspberry Pi Zero, so it is written folder by
folder in small transactions (the photos of the scanned folders are usable at
once) and resumes after the last written folder when it was stopped. Photos of
folders that are gone are removed only when the whole pass is done (each folder
of the pass is marked as seen), so a stopped scan never removes photos. That end
is written in small transactions too (the photos outside the seen folders, then
the folder state; ``scan:swept`` marks the first part done), so the photo change
of the other process isn't kept waiting. The service runs full scans in the
background (``epiframe index``); a photo change then skips the source while a
full scan is due or running (``full_scans=False``).

A folder that is missing, unreadable or completely empty while the index has
photos of it is **unavailable** (e.g. a NAS share or a USB drive not mounted:
its mount point is an empty folder): the index is left as it is, so the photos
and their shown flags are back when it is mounted again, instead of being
removed by the next scan and indexed as new (``ScanResult.unavailable``).

The id of a local photo is its path (as configured, e.g. ``photos/a.jpg``) and
its time is the file modification time.
"""

import os
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo

LOCAL_SOURCE = "Local"
FULL_SCAN_INTERVAL = timedelta(days=1)

# a full scan is written every CHUNK_FILES files or CHUNK_FOLDERS folders
CHUNK_FILES = 2000
CHUNK_FOLDERS = 100

# source_state keys: one per folder, the scan settings and the last full scan;
# during a full scan: its settings, the last written folder and the seen folders
FOLDER_KEY = "folder:"
SETTINGS_KEY = "scan:settings"
FULL_SCAN_KEY = "scan:full"
PASS_KEY = "scan:pass"  # noqa: S105 (not a password)
RESUME_KEY = "scan:resume"
SEEN_KEY = "seen:"
SWEPT_KEY = "scan:swept"  # the photos outside the seen folders are removed
# folder state keys removed in one transaction at the end of a full scan
STATE_CHUNK = 500

# progress of a full scan: folders written, folders of the last full scan with
# the same settings (an estimate of the total; None without one, e.g. on the
# first scan, also when it was stopped and resumed)
Progress = Callable[[int, int | None], None]


def create_directory(directory: str) -> str:
    """Config conversion of ``local_path``: create the folder if it is missing."""
    os.makedirs(directory, exist_ok=True)
    return directory


@dataclass(frozen=True)
class Folder:
    """A scanned folder: its modification time and its photo files."""

    path: str
    mtime_ns: int
    files: list[os.DirEntry[str]]


@dataclass(frozen=True)
class ScanResult:
    folders: int  # folders found
    scanned: int  # folders read file by file
    photos: int  # photos of the source after the scan
    full: bool
    deferred: bool = False  # a full scan is due or running: nothing was done
    unavailable: bool = False  # missing or empty (not mounted?): nothing was done


def _order(path: str) -> tuple[str, ...]:
    """Sort key of the walk: pre-order with sorted names = the order of the path
    components."""
    return tuple(path.split(os.sep))


def _report(progress: Progress | None, done: int, total: int | None) -> None:
    if progress:
        progress(done, total)


def _keys(state: dict[str, str], prefix: str) -> set[str]:
    return {key.removeprefix(prefix) for key in state if key.startswith(prefix)}


def _remove_state(index: PhotoIndex, keys: list[str]) -> None:
    """Remove the state ``keys`` in transactions of ``STATE_CHUNK``."""
    for start in range(0, len(keys), STATE_CHUNK):
        index.remove_source_state(LOCAL_SOURCE, keys[start : start + STATE_CHUNK])


def _folder_id(status: os.stat_result) -> tuple[int, int]:
    return status.st_dev, status.st_ino


class LocalSource:
    """Photos with one of ``extensions`` in ``directory`` (and its subfolders)."""

    def __init__(
        self,
        directory: str,
        recursive: bool,
        extensions: Collection[str],
        full_scan_interval: timedelta = FULL_SCAN_INTERVAL,
    ) -> None:
        self.directory = os.path.normpath(directory)
        self.recursive = recursive
        self.extensions = frozenset(extension.lower() for extension in extensions)
        self.full_scan_interval = full_scan_interval

    @property
    def settings(self) -> str:
        """Scan settings; a change forces a full scan."""
        extensions = ",".join(sorted(self.extensions))
        return f"{self.directory}|{int(self.recursive)}|{extensions}"

    # -------------------------------------------------------------- file system

    def _is_photo(self, entry: os.DirEntry[str]) -> bool:
        extension = entry.name.rpartition(".")[2].lower()
        return extension in self.extensions and entry.is_file()

    def folders(self) -> Iterator[Folder]:
        """Folders in pre-order (sorted by name); hidden entries are skipped.

        Unreadable folders are skipped; symbolic links to folders are followed
        once (no loops).
        """
        return self._walk(self.directory, set(), set())

    def _walk(
        self, start: str, visited: set[tuple[int, int]], known: Collection[str]
    ) -> Iterator[Folder]:
        """``start`` and its subfolders in pre-order, except the ``known`` ones
        (with theirs) and those ``visited`` (already found by another path)."""
        pending = [start]
        while pending:
            path = pending.pop()
            folder = self._read_folder(path, visited)
            if folder is None:
                continue
            entries, mtime_ns = folder
            subfolders, files = self._split(entries)
            pending.extend(reversed([sub for sub in subfolders if sub not in known]))
            yield Folder(path, mtime_ns, files)

    def _split(
        self, entries: list[os.DirEntry[str]]
    ) -> tuple[list[str], list[os.DirEntry[str]]]:
        """Subfolder paths (when recursive) and photo files of a folder."""
        visible = [entry for entry in entries if not entry.name.startswith(".")]
        folders = filter(os.DirEntry.is_dir, visible) if self.recursive else ()
        return [entry.path for entry in folders], list(filter(self._is_photo, visible))

    @staticmethod
    def _read_folder(
        path: str, visited: set[tuple[int, int]]
    ) -> tuple[list[os.DirEntry[str]], int] | None:
        try:
            status = os.stat(path)
            if _folder_id(status) in visited:
                return None
            visited.add(_folder_id(status))
            with os.scandir(path) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError:
            return None
        return entries, status.st_mtime_ns

    @staticmethod
    def _photos(folder: Folder) -> Iterator[Photo]:
        for entry in folder.files:
            try:
                mtime = entry.stat().st_mtime
            except OSError:  # removed during the scan
                continue
            yield Photo(entry.path, LOCAL_SOURCE, datetime.fromtimestamp(mtime))

    def photos(self) -> Iterator[Photo]:
        """All photos (a full scan)."""
        for folder in self.folders():
            yield from self._photos(folder)

    def empty(self) -> bool:
        """The folder is missing, unreadable or has no entries at all."""
        try:
            with os.scandir(self.directory) as iterator:
                return next(iterator, None) is None
        except OSError:
            return True

    # -------------------------------------------------------------------- index

    def sync(
        self,
        index: PhotoIndex,
        now: datetime | None = None,
        *,
        full_scans: bool = True,
        progress: Progress | None = None,
    ) -> ScanResult:
        """Bring the photos of this source in ``index`` up to date.

        With ``full_scans=False`` a due or running full scan is left to the
        background indexing: nothing is done (``ScanResult.deferred``). An
        unavailable folder changes nothing (``ScanResult.unavailable``).
        """
        now = now or datetime.now()
        # not counted: a count reads every photo of the source (a second on a Zero)
        if index.has_photos(LOCAL_SOURCE) and self.empty():
            count = index.count_source(LOCAL_SOURCE)
            return ScanResult(0, 0, count, full=False, unavailable=True)
        return self._scan(index, now, full_scans, progress)

    def _scan(
        self,
        index: PhotoIndex,
        now: datetime,
        full_scans: bool,
        progress: Progress | None,
    ) -> ScanResult:
        """The full scan (when due) or the incremental scan of :meth:`sync`."""
        state = index.source_state(LOCAL_SOURCE)
        if self.full_scan_pending(state, now):
            if not full_scans:
                count = index.count_source(LOCAL_SOURCE)
                return ScanResult(0, 0, count, full=True, deferred=True)
            folders = self._full_scan(index, state, now, progress)
            return ScanResult(folders, folders, index.count_source(LOCAL_SOURCE), True)
        with index.batch():
            folders, scanned = self._incremental_scan(
                index,
                {path: state[FOLDER_KEY + path] for path in _keys(state, FOLDER_KEY)},
            )
        return ScanResult(folders, scanned, index.count_source(LOCAL_SOURCE), False)

    def full_scan_pending(self, state: dict[str, str], now: datetime) -> bool:
        """A full scan is running (stopped midway) or due."""
        last = state.get(FULL_SCAN_KEY)
        return (
            PASS_KEY in state
            or state.get(SETTINGS_KEY) != self.settings
            or last is None
            or now - datetime.fromisoformat(last) >= self.full_scan_interval
        )

    # ---------------------------------------------------------------- full scan

    def _full_scan(
        self,
        index: PhotoIndex,
        state: dict[str, str],
        now: datetime,
        progress: Progress | None,
    ) -> int:
        """Scan every file, folder by folder; return the number of folders."""
        resume = self._start_pass(index, state)
        done = len(_keys(state, SEEN_KEY)) if resume else 0
        total = self._estimate(state)
        for chunk in self._chunks(resume):
            done += self._write_chunk(index, chunk)
            _report(progress, done, total)
        return self._finish_pass(index, now) or done

    def _estimate(self, state: dict[str, str]) -> int | None:
        """The folders of the last full scan with the same settings; the folder
        state of a stopped first scan or of other settings is no estimate."""
        if state.get(SETTINGS_KEY) != self.settings:
            return None
        return len(_keys(state, FOLDER_KEY)) or None

    def _chunks(self, resume: str | None) -> Iterator[list[Folder]]:
        """The folders after ``resume`` in chunks of ``CHUNK_FILES`` files or
        ``CHUNK_FOLDERS`` folders."""
        chunk: list[Folder] = []
        for folder in self._folders_after(resume):
            chunk.append(folder)
            if self._full(chunk):
                yield chunk
                chunk = []
        if chunk:
            yield chunk

    def _folders_after(self, resume: str | None) -> Iterator[Folder]:
        """The folders of the walk after ``resume`` (written before the scan
        was stopped), all of them without it."""
        for folder in self.folders():
            if resume is None or _order(folder.path) > _order(resume):
                yield folder

    def _start_pass(self, index: PhotoIndex, state: dict[str, str]) -> str | None:
        """The last written folder of a stopped pass with the same settings; else
        a new pass is started (``None``)."""
        if state.get(PASS_KEY) == self.settings:
            return state.get(RESUME_KEY)
        with index.batch():
            seen = (SEEN_KEY + path for path in _keys(state, SEEN_KEY))
            index.remove_source_state(LOCAL_SOURCE, [*seen, RESUME_KEY, SWEPT_KEY])
            index.set_source_state(LOCAL_SOURCE, {PASS_KEY: self.settings})
        return None

    @staticmethod
    def _full(chunk: list[Folder]) -> bool:
        files = sum(len(folder.files) for folder in chunk)
        return files >= CHUNK_FILES or len(chunk) >= CHUNK_FOLDERS

    def _write_chunk(self, index: PhotoIndex, chunk: list[Folder]) -> int:
        """Write the folders of ``chunk`` in one transaction; return their number."""
        with index.batch():
            for folder in chunk:
                self._sync_folder(index, folder)
            index.set_source_state(
                LOCAL_SOURCE,
                dict.fromkeys((SEEN_KEY + folder.path for folder in chunk), "")
                | {RESUME_KEY: chunk[-1].path},
            )
        return len(chunk)

    def _finish_pass(self, index: PhotoIndex, now: datetime) -> int:
        """Remove the photos outside the folders the pass saw (gone folders, old
        settings, photos without folder state) and the state of the pass, in
        small transactions; return the number of folders.

        Stopped midway, it is done again: the sweep and the removal of the gone
        folders need every seen folder, so the seen marks go only after
        ``SWEPT_KEY`` is written.
        """
        state = index.source_state(LOCAL_SOURCE)
        seen = _keys(state, SEEN_KEY)
        if SWEPT_KEY not in state:
            index.keep_folders(LOCAL_SOURCE, seen)
            gone = _keys(state, FOLDER_KEY) - seen
            _remove_state(index, sorted(FOLDER_KEY + path for path in gone))
            index.set_source_state(LOCAL_SOURCE, {SWEPT_KEY: ""})
        _remove_state(index, sorted(SEEN_KEY + path for path in seen))
        with index.batch():
            index.remove_source_state(LOCAL_SOURCE, [PASS_KEY, RESUME_KEY, SWEPT_KEY])
            index.set_source_state(
                LOCAL_SOURCE,
                {SETTINGS_KEY: self.settings, FULL_SCAN_KEY: now.isoformat()},
            )
        return len(seen)

    # --------------------------------------------------------- incremental scan

    def _incremental_scan(
        self, index: PhotoIndex, known: dict[str, str]
    ) -> tuple[int, int]:
        """Read the changed folders and the new ones in them; return the number
        of folders and of the folders read."""
        changed, gone, visited = self._check(known)
        scanned = 0
        for path in changed:
            # the changed folder first, then the new folders found in it
            visited.discard(changed[path])
            for folder in self._walk(path, visited, known):
                self._sync_folder(index, folder)
                scanned += 1
        for path in gone:
            index.remove_photos(LOCAL_SOURCE, index.child_ids(LOCAL_SOURCE, path + "/"))
        index.remove_source_state(LOCAL_SOURCE, (FOLDER_KEY + path for path in gone))
        new = scanned - len(changed)
        return len(known) - len(gone) + new, scanned

    @staticmethod
    def _check(
        known: dict[str, str],
    ) -> tuple[dict[str, tuple[int, int]], list[str], set[tuple[int, int]]]:
        """Ask the ``known`` folders for their time (no listing): the changed
        ones in walk order (with their ids), the gone ones and the ids of all
        found (a new folder reached by another path is not read twice)."""
        changed: dict[str, tuple[int, int]] = {}
        gone: list[str] = []
        visited: set[tuple[int, int]] = set()
        for path in sorted(known, key=_order):
            try:
                status = os.stat(path)
            except OSError:  # removed, renamed, unreadable
                gone.append(path)
                continue
            visited.add(_folder_id(status))
            if known[path] != str(status.st_mtime_ns):
                changed[path] = _folder_id(status)
        return changed, gone, visited

    def _sync_folder(self, index: PhotoIndex, folder: Folder) -> None:
        photos = list(self._photos(folder))
        index.add_photos(photos)
        removed = index.child_ids(LOCAL_SOURCE, folder.path + "/") - {
            photo.id for photo in photos
        }
        index.remove_photos(LOCAL_SOURCE, removed)
        index.set_source_state(
            LOCAL_SOURCE, {FOLDER_KEY + folder.path: str(folder.mtime_ns)}
        )
