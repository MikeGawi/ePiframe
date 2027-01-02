import os
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from epiframe.photos import index as index_module
from epiframe.photos.index import PhotoIndex
from epiframe.photos.selection import Selection
from epiframe.sources import local as local_module
from epiframe.sources.local import (
    FOLDER_KEY,
    FULL_SCAN_KEY,
    LOCAL_SOURCE,
    RESUME_KEY,
    SETTINGS_KEY,
    Folder,
    LocalSource,
    ScanResult,
    create_directory,
)

EXTENSIONS = ["jpg", "png"]
NOW = datetime(2026, 11, 22, 12)
MTIME = datetime(2024, 5, 1, 10).timestamp()


def touch(path: Path, mtime: float = MTIME) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    os.utime(path, (mtime, mtime))
    return path


def freeze(folder: Path, mtime_ns: int = 1_000_000_000) -> None:
    """Set the folder time back, as if nothing had changed in it."""
    os.utime(folder, ns=(mtime_ns, mtime_ns))


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path / "photos"
    touch(root / "b.jpg")
    touch(root / "a.JPG")
    touch(root / "notes.txt")
    touch(root / ".hidden.jpg")
    touch(root / "2024" / "x.png")
    touch(root / ".cache" / "y.jpg")
    touch(root / "2023" / "deep" / "z.jpg")
    return root


@pytest.fixture
def index(tmp_path: Path) -> Iterator[PhotoIndex]:
    with PhotoIndex(tmp_path / "photos.db") as photo_index:
        yield photo_index


def ids(index: PhotoIndex) -> list[str]:
    """Photo ids in the index's natural order."""
    result = []
    photo = index.next_photo(Selection())
    while photo and photo.id not in result:
        result.append(photo.id)
        photo = index.next_photo(Selection(), after=photo)
    return [os.path.relpath(photo_id) for photo_id in result]


def test_create_directory(tmp_path: Path) -> None:
    folder = tmp_path / "new" / "photos"

    assert create_directory(str(folder)) == str(folder)
    assert folder.is_dir()
    assert create_directory(str(folder)) == str(folder)


def test_photos_recursive(library: Path) -> None:
    source = LocalSource(str(library) + "/", True, EXTENSIONS)

    photos = list(source.photos())

    assert [os.path.relpath(photo.id, library) for photo in photos] == [
        "a.JPG",
        "b.jpg",
        "2023/deep/z.jpg",
        "2024/x.png",
    ]
    assert all(photo.source == LOCAL_SOURCE for photo in photos)
    assert photos[0].created == datetime.fromtimestamp(MTIME)
    assert photos[0].id == f"{library}/a.JPG"


def test_photos_not_recursive(library: Path) -> None:
    source = LocalSource(str(library), False, EXTENSIONS)

    assert [Path(photo.id).name for photo in source.photos()] == ["a.JPG", "b.jpg"]


def test_relative_ids(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(library.parent)

    photos = list(LocalSource("photos/", False, EXTENSIONS).photos())

    assert [photo.id for photo in photos] == ["photos/a.JPG", "photos/b.jpg"]


def test_missing_folder(tmp_path: Path) -> None:
    assert list(LocalSource(str(tmp_path / "missing"), True, EXTENSIONS).photos()) == []


def test_unreadable_folder_is_skipped(library: Path) -> None:
    locked = library / "2024"
    locked.chmod(0)
    try:
        if os.access(locked, os.R_OK):  # pragma: no cover (running as root)
            pytest.skip("permissions are not enforced")
        names = [
            Path(p.id).name
            for p in LocalSource(str(library), True, EXTENSIONS).photos()
        ]
    finally:
        locked.chmod(0o755)

    assert names == ["a.JPG", "b.jpg", "z.jpg"]


def test_symlink_loops_are_followed_once(library: Path) -> None:
    (library / "2024" / "loop").symlink_to(library)
    (library / "link").symlink_to(library / "2023")

    names = [
        Path(p.id).name for p in LocalSource(str(library), True, EXTENSIONS).photos()
    ]

    assert sorted(names) == ["a.JPG", "b.jpg", "x.png", "z.jpg"]


def test_vanished_file_is_skipped(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = LocalSource(str(library), False, EXTENSIONS)
    folder = next(source.folders())
    (library / "a.JPG").unlink()

    photos = list(source._photos(folder))

    assert [Path(photo.id).name for photo in photos] == ["b.jpg"]


def test_first_sync_is_a_full_scan(library: Path, index: PhotoIndex) -> None:
    result = LocalSource(str(library), True, EXTENSIONS).sync(index, NOW)

    assert result.full is True
    assert (result.folders, result.scanned, result.photos) == (4, 4, 4)
    state = index.source_state(LOCAL_SOURCE)
    assert state[FULL_SCAN_KEY] == NOW.isoformat()
    assert state[SETTINGS_KEY] == f"{library}|1|jpg,png"
    assert sum(key.startswith(FOLDER_KEY) for key in state) == 4


def test_unchanged_folders_are_not_read(library: Path, index: PhotoIndex) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)

    result = source.sync(index, NOW + timedelta(hours=1))

    assert result.full is False
    assert (result.folders, result.scanned, result.photos) == (4, 0, 4)


def test_changed_folder_is_read(library: Path, index: PhotoIndex) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    before = ids(index)

    touch(library / "2024" / "new.jpg")
    (library / "2023" / "deep" / "z.jpg").unlink()
    result = source.sync(index, NOW + timedelta(hours=1))

    assert (result.scanned, result.photos) == (2, 4)
    # new photos are appended, the others keep their place
    assert ids(index) == [
        *[photo_id for photo_id in before if not photo_id.endswith("z.jpg")],
        os.path.relpath(library / "2024" / "new.jpg"),
    ]


def test_file_changes_in_unchanged_folder_wait_for_full_scan(
    library: Path, index: PhotoIndex
) -> None:
    source = LocalSource(str(library), False, EXTENSIONS)
    source.sync(index, NOW)
    freeze(library)
    source.sync(index, NOW)  # folder time stored after the freeze

    touch(library / "c.jpg")
    freeze(library)  # e.g. a file system that doesn't update folder times
    assert source.sync(index, NOW + timedelta(hours=1)).photos == 2

    result = source.sync(index, NOW + timedelta(days=1))
    assert result.full is True
    assert result.photos == 3


def test_removed_folder(library: Path, index: PhotoIndex) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)

    for path in sorted((library / "2023").rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
        else:
            path.rmdir()
    (library / "2023").rmdir()
    result = source.sync(index, NOW + timedelta(hours=1))

    assert (result.folders, result.photos) == (2, 3)  # 2023 and 2023/deep are gone
    assert not any("2023" in key for key in index.source_state(LOCAL_SOURCE))
    assert "z.jpg" not in " ".join(ids(index))


def test_settings_change_forces_full_scan(library: Path, index: PhotoIndex) -> None:
    LocalSource(str(library), True, EXTENSIONS).sync(index, NOW)

    result = LocalSource(str(library), False, EXTENSIONS).sync(
        index, NOW + timedelta(hours=1)
    )

    assert result.full is True
    assert (result.folders, result.photos) == (1, 2)
    folders = [
        key for key in index.source_state(LOCAL_SOURCE) if key.startswith(FOLDER_KEY)
    ]
    assert folders == [FOLDER_KEY + str(library)]


def test_full_scan_keeps_places_and_drops_unknown_photos(
    library: Path, index: PhotoIndex
) -> None:
    # e.g. photos indexed by 3.6 (no folder state) from an old local_path
    old = LocalSource(str(library / "2024"), False, EXTENSIONS)
    index.replace_source(LOCAL_SOURCE, old.photos())
    index.replace_source(
        LOCAL_SOURCE,
        [*old.photos(), *LocalSource(str(library), False, EXTENSIONS).photos()],
    )

    LocalSource(str(library), False, EXTENSIONS).sync(index, NOW)

    assert [Path(photo_id).name for photo_id in ids(index)] == ["a.JPG", "b.jpg"]


def test_failed_sync_writes_nothing(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    touch(library / "2024" / "new.jpg")

    def broken(*arguments: object) -> None:
        raise OSError("SD card error")

    monkeypatch.setattr(index, "remove_source_state", broken)
    with pytest.raises(OSError, match="SD card error"):
        source.sync(index, NOW + timedelta(hours=1))

    assert index.count_source(LOCAL_SOURCE) == 4


# ---------------------------------------------------- chunked, resumable scan


@pytest.fixture
def one_folder_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_module, "CHUNK_FOLDERS", 1)


class Stop(Exception):
    """The scan was stopped (the service stopped it, a power cut)."""


def stop_after(
    monkeypatch: pytest.MonkeyPatch, source: LocalSource, folders: int
) -> None:
    """Stop the full scan of ``source`` after ``folders`` written folders."""
    write = source._write_chunk
    written: list[int] = []

    def limited(index: PhotoIndex, chunk: list[Folder]) -> int:
        if sum(written) >= folders:
            raise Stop
        written.append(write(index, chunk))
        return written[-1]

    monkeypatch.setattr(source, "_write_chunk", limited)


def record(
    monkeypatch: pytest.MonkeyPatch,
    source: LocalSource,
    method: str,
    what: Callable[[Any], object],
) -> list[object]:
    """Record ``what`` of the last argument of every call of ``method``."""
    original = getattr(source, method)
    calls: list[object] = []

    def recording(index: PhotoIndex, argument: Any) -> Any:
        calls.append(what(argument))
        return original(index, argument)

    monkeypatch.setattr(source, method, recording)
    return calls


def test_deferred_full_scan(library: Path, index: PhotoIndex) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)

    result = source.sync(index, NOW, full_scans=False)

    assert result == ScanResult(0, 0, 0, full=True, deferred=True)
    assert index.source_state(LOCAL_SOURCE) == {}


@pytest.mark.usefixtures("one_folder_chunks")
def test_full_scan_reports_progress(library: Path, index: PhotoIndex) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    progress: list[tuple[int, int | None]] = []
    source.sync(index, NOW)  # 4 folders: photos, 2023, 2023/deep, 2024

    source.sync(
        index, NOW + timedelta(days=2), progress=lambda *done: progress.append(done)
    )

    assert progress == [(1, 4), (2, 4), (3, 4), (4, 4)]


@pytest.mark.usefixtures("one_folder_chunks")
def test_resumed_first_scan_has_no_estimate(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    stop_after(monkeypatch, source, 2)
    with pytest.raises(Stop):
        source.sync(index, NOW)
    monkeypatch.undo()
    progress: list[tuple[int, int | None]] = []

    source.sync(index, NOW, progress=lambda *done: progress.append(done))

    # one chunk (undo() reset the chunk size) after the 2 written folders, whose
    # folder state is no total
    assert progress == [(4, None)]


@pytest.mark.usefixtures("one_folder_chunks")
def test_new_settings_have_no_estimate(library: Path, index: PhotoIndex) -> None:
    LocalSource(str(library), False, EXTENSIONS).sync(index, NOW)
    progress: list[tuple[int, int | None]] = []

    LocalSource(str(library), True, EXTENSIONS).sync(
        index, NOW, progress=lambda *done: progress.append(done)
    )

    assert progress == [(1, None), (2, None), (3, None), (4, None)]


@pytest.mark.usefixtures("one_folder_chunks")
def test_stopped_full_scan_resumes(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    stop_after(monkeypatch, source, 2)

    with pytest.raises(Stop):
        source.sync(index, NOW)

    # the written folders (photos, 2023) are usable at once; the scan is still due
    assert sorted(Path(i).name for i in ids(index)) == ["a.JPG", "b.jpg"]
    state = index.source_state(LOCAL_SOURCE)
    assert source.full_scan_pending(state, NOW)
    assert state[RESUME_KEY] == str(library / "2023")
    monkeypatch.undo()
    resumed = record(monkeypatch, source, "_sync_folder", lambda folder: folder.path)

    result = source.sync(index, NOW)

    assert resumed == [str(library / "2023" / "deep"), str(library / "2024")]
    assert result == ScanResult(4, 4, 4, True)
    assert not source.full_scan_pending(index.source_state(LOCAL_SOURCE), NOW)
    assert not [key for key in index.source_state(LOCAL_SOURCE) if "seen:" in key]


@pytest.mark.usefixtures("one_folder_chunks")
def test_stopped_full_scan_removes_nothing(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    for path in (library / "2024").iterdir():
        path.unlink()
    (library / "2024").rmdir()
    stop_after(monkeypatch, source, 1)

    with pytest.raises(Stop):
        source.sync(index, NOW + timedelta(days=2))

    assert index.count_source(LOCAL_SOURCE) == 4  # x.png only goes with the pass
    monkeypatch.undo()
    source.sync(index, NOW + timedelta(days=2))
    assert index.count_source(LOCAL_SOURCE) == 3


@pytest.mark.usefixtures("one_folder_chunks")
def test_new_settings_restart_a_stopped_scan(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    recursive = LocalSource(str(library), True, EXTENSIONS)
    stop_after(monkeypatch, recursive, 2)
    with pytest.raises(Stop):
        recursive.sync(index, NOW)
    monkeypatch.undo()

    result = LocalSource(str(library), False, EXTENSIONS).sync(index, NOW)

    assert result == ScanResult(1, 1, 2, True)
    assert sorted(Path(i).name for i in ids(index)) == ["a.JPG", "b.jpg"]


def test_chunks_of_files(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(local_module, "CHUNK_FILES", 2)  # the root folder: 2 photos
    source = LocalSource(str(library), True, EXTENSIONS)
    chunks = record(monkeypatch, source, "_write_chunk", len)

    source.sync(index, NOW)

    assert chunks == [1, 3]


def test_full_scan_of_an_empty_folder(tmp_path: Path, index: PhotoIndex) -> None:
    (tmp_path / "empty").mkdir()
    source = LocalSource(str(tmp_path / "empty"), True, EXTENSIONS)

    assert source.sync(index, NOW) == ScanResult(1, 1, 0, True)


def test_full_scan_of_a_missing_folder(tmp_path: Path, index: PhotoIndex) -> None:
    source = LocalSource(str(tmp_path / "missing"), True, EXTENSIONS)

    assert source.sync(index, NOW) == ScanResult(0, 0, 0, True)


# ------------------------------------------------- unavailable folder (not mounted)


def unmount(library: Path, how: str) -> Path:
    """Move the library away; ``empty`` leaves the empty mount point behind."""
    away = library.with_name("share")
    library.rename(away)
    if how == "empty":
        library.mkdir()
    return away


@pytest.mark.parametrize("how", ["empty", "missing"])
@pytest.mark.parametrize("later", [timedelta(hours=1), timedelta(days=2)])
def test_unavailable_folder_keeps_the_index(
    library: Path, index: PhotoIndex, how: str, later: timedelta
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    first = index.next_photo(Selection())
    assert first
    index.mark_shown(first, Selection())
    state = index.source_state(LOCAL_SOURCE)

    away = unmount(library, how)
    result = source.sync(index, NOW + later)  # incremental / full scan due

    assert result == ScanResult(0, 0, 4, full=False, unavailable=True)
    assert index.source_state(LOCAL_SOURCE) == state
    if how == "empty":
        library.rmdir()
    away.rename(library)  # mounted again: the shown flags are still there
    source.sync(index, NOW + later)
    assert index.count_source(LOCAL_SOURCE) == 4
    assert shown(index) == [first.id]


def shown(index: PhotoIndex) -> list[str]:
    rows = index._connection.execute("SELECT id FROM photos WHERE shown = 1")
    return [row[0] for row in rows]


def test_unavailable_folder_keeps_a_stopped_full_scan(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    monkeypatch.setattr(local_module, "CHUNK_FOLDERS", 1)
    stop_after(monkeypatch, source, 1)
    with pytest.raises(Stop):
        source.sync(index, NOW + timedelta(days=2))
    monkeypatch.undo()
    state = index.source_state(LOCAL_SOURCE)

    unmount(library, "empty")
    result = source.sync(index, NOW + timedelta(days=2))

    assert result.unavailable is True
    assert index.source_state(LOCAL_SOURCE) == state


def test_unavailable_folder_before_a_deferred_full_scan(
    library: Path, index: PhotoIndex
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    unmount(library, "missing")

    result = source.sync(index, NOW + timedelta(days=2), full_scans=False)

    assert (result.unavailable, result.deferred) == (True, False)


def test_folder_with_empty_subfolders_is_scanned(
    library: Path, index: PhotoIndex
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    for path in sorted(library.rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
        elif path.name != "2024":
            path.rmdir()

    result = source.sync(index, NOW + timedelta(hours=1))

    assert (result.unavailable, result.photos) == (False, 0)


@pytest.mark.parametrize(
    ("entries", "empty"), [(None, True), ([], True), ([".hidden"], False)]
)
def test_empty(tmp_path: Path, entries: list[str] | None, empty: bool) -> None:
    folder = tmp_path / "photos"
    if entries is not None:
        folder.mkdir()
    for name in entries or ():
        touch(folder / name)

    assert LocalSource(str(folder), True, EXTENSIONS).empty() is empty


# ------------------------------------------------------ incremental scan (2.6)


def listed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The folders the scan lists (``os.scandir``)."""
    paths: list[str] = []
    scandir = os.scandir

    def recording(path: str) -> Any:
        paths.append(os.path.relpath(path))
        return scandir(path)

    monkeypatch.setattr(os, "scandir", recording)
    return paths


def test_only_changed_folders_are_listed(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    paths = listed(monkeypatch)

    source.sync(index, NOW + timedelta(hours=1))
    touch(library / "2023" / "deep" / "new.jpg")
    source.sync(index, NOW + timedelta(hours=2))

    # empty() lists the root (the unavailable check), only "deep" is read
    assert paths == [os.path.relpath(library)] * 2 + [
        os.path.relpath(library / "2023" / "deep")
    ]


def test_new_folders_in_a_changed_folder(library: Path, index: PhotoIndex) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)

    touch(library / "2024" / "trip" / "day1" / "a.jpg")
    touch(library / "2024" / "trip" / "b.jpg")
    touch(library / "2024" / "trip" / ".thumbs" / "c.jpg")
    result = source.sync(index, NOW + timedelta(hours=1))

    assert (result.folders, result.scanned, result.photos) == (6, 3, 6)
    assert [Path(photo_id).name for photo_id in ids(index)][-2:] == ["b.jpg", "a.jpg"]
    state = index.source_state(LOCAL_SOURCE)
    assert FOLDER_KEY + str(library / "2024" / "trip" / "day1") in state
    assert source.sync(index, NOW + timedelta(hours=2)).scanned == 0


def test_renamed_folder(library: Path, index: PhotoIndex) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)

    (library / "2023").rename(library / "2022")
    result = source.sync(index, NOW + timedelta(hours=1))

    assert (result.folders, result.scanned, result.photos) == (4, 3, 4)
    assert "2023" not in " ".join([*ids(index), *index.source_state(LOCAL_SOURCE)])
    assert os.path.relpath(library / "2022" / "deep" / "z.jpg") in ids(index)


def test_new_link_to_a_known_folder_is_not_read_twice(
    library: Path, index: PhotoIndex
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)

    (library / "2024" / "same").symlink_to(library / "2023")
    result = source.sync(index, NOW + timedelta(hours=1))

    assert (result.scanned, result.photos) == (1, 4)


def test_changed_folder_gone_before_it_is_read(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    touch(library / "2024" / "new.jpg")
    monkeypatch.setattr(source, "_read_folder", lambda path, visited: None)

    result = source.sync(index, NOW + timedelta(hours=1))

    assert (result.scanned, result.photos) == (0, 4)  # the next scan finds it gone


def test_unavailable_check_doesnt_count_the_photos(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    counts: list[str] = []
    count = index.count_source

    def counting(name: str) -> int:
        counts.append(name)
        return count(name)

    monkeypatch.setattr(index, "count_source", counting)

    source.sync(index, NOW + timedelta(hours=1))

    assert counts == [LOCAL_SOURCE]  # the photos of the result


# ----------------------------------------------------- the end of a full scan


@pytest.fixture
def small_transactions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_module, "STATE_CHUNK", 1)
    monkeypatch.setattr(index_module, "SWEEP_ROWS", 1)


@pytest.mark.usefixtures("small_transactions")
def test_end_of_a_full_scan_in_small_transactions(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    for path in (library / "2024").iterdir():
        path.unlink()
    (library / "2024").rmdir()
    removals: list[list[str]] = []
    remove = index.remove_source_state

    def recording(name: str, keys: Any) -> None:
        removals.append(list(keys))
        remove(name, removals[-1])

    monkeypatch.setattr(index, "remove_source_state", recording)

    source.sync(index, NOW + timedelta(days=2))

    assert index.count_source(LOCAL_SOURCE) == 3
    # the gone folder, the 3 seen marks one by one, then the pass in one
    assert [len(keys) for keys in removals][-5:] == [1, 1, 1, 1, 3]
    state = index.source_state(LOCAL_SOURCE)
    assert not [key for key in state if key.startswith("seen:") or "2024" in key]
    assert local_module.SWEPT_KEY not in state


def stop_at(monkeypatch: pytest.MonkeyPatch, index: PhotoIndex, prefix: str) -> None:
    """Stop the end of the pass at the first removal of ``prefix`` keys."""
    remove = index.remove_source_state

    def stopping(source: str, keys: Any) -> None:
        keys = list(keys)
        if keys and keys[0].startswith(prefix):
            raise Stop
        remove(source, keys)

    monkeypatch.setattr(index, "remove_source_state", stopping)


@pytest.mark.parametrize("prefix", [FOLDER_KEY, "seen:"])
def test_stopped_end_of_a_full_scan_is_done_again(
    library: Path, index: PhotoIndex, monkeypatch: pytest.MonkeyPatch, prefix: str
) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    (library / "2024" / "x.png").unlink()
    (library / "2024").rmdir()
    stop_at(monkeypatch, index, prefix)

    with pytest.raises(Stop):
        source.sync(index, NOW + timedelta(days=2))
    assert index.count_source(LOCAL_SOURCE) == 3  # swept already
    monkeypatch.undo()

    result = source.sync(index, NOW + timedelta(days=2))

    assert result.full is True
    assert index.count_source(LOCAL_SOURCE) == 3
    assert not source.full_scan_pending(index.source_state(LOCAL_SOURCE), NOW)
    assert sorted(Path(i).name for i in ids(index)) == ["a.JPG", "b.jpg", "z.jpg"]


def test_new_settings_forget_a_swept_pass(library: Path, index: PhotoIndex) -> None:
    source = LocalSource(str(library), True, EXTENSIONS)
    source.sync(index, NOW)
    index.set_source_state(
        LOCAL_SOURCE, {"scan:pass": "old", local_module.SWEPT_KEY: ""}
    )

    source.sync(index, NOW)

    assert index.count_source(LOCAL_SOURCE) == 4  # swept with this pass
    assert local_module.SWEPT_KEY not in index.source_state(LOCAL_SOURCE)
