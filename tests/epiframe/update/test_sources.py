import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from epiframe.core.files import try_lock
from epiframe.core.media_types import EXTENSIONS
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Details, Photo
from epiframe.plugins.base import SourceChanges
from epiframe.plugins.problems import ProblemStore
from epiframe.processing.imagemagick import ImageMagick
from epiframe.sources import drive as drive_module
from epiframe.sources import local as local_module
from epiframe.sources.drive import DRIVE_SOURCE, FOLDER_TYPE, DriveFile, DriveSource
from epiframe.sources.local import (
    FOLDER_KEY,
    LOCAL_SOURCE,
    PASS_KEY,
    SEEN_KEY,
    SETTINGS_KEY,
)
from epiframe.update import UpdateError
from epiframe.update import sources as sources_module
from epiframe.update.sources import (
    DETAILS,
    DETAILS_TIMEOUT,
    NO_SOURCES,
    Sources,
    _local_progress,
    drive_source,
    index_lock_file,
    indexing_text,
    run_indexing,
)
from tests.epiframe.photos.test_details import write_photo
from tests.epiframe.update.conftest import MakeConfig, add_photo, make_plugin
from tests.helpers.fake_drive import ROOT, FakeDrive, photo
from tests.helpers.service_account import ACCOUNT, write_key

FOLDER = "1AbC-dEf_123456789"
CREATED = datetime(2024, 5, 1, 10)


def fake_drive() -> FakeDrive:
    drive = FakeDrive()
    drive.files[ROOT] = DriveFile(ROOT, "Photos", FOLDER_TYPE)
    return drive


def unused_drive() -> DriveSource:
    raise AssertionError("Drive is disabled")


@pytest.fixture
def index(tmp_path: Path) -> Iterator[PhotoIndex]:
    with PhotoIndex(tmp_path / "photos.db") as index:
        yield index


def ids(index: PhotoIndex, source: str) -> int:
    return index.count_source(source)


def test_no_sources(make_config: MakeConfig, plugins: MagicMock) -> None:
    sources = Sources(make_config(use_local="0"), plugins, unused_drive)

    with pytest.raises(UpdateError, match=NO_SOURCES):
        sources.check()


@pytest.mark.parametrize(
    "entries", [{"use_local": "1"}, {"use_local": "0", "use_drive": "1"}]
)
def test_enabled_source(
    make_config: MakeConfig, plugins: MagicMock, entries: dict[str, str]
) -> None:
    Sources(make_config(**entries), plugins, unused_drive).check()


def test_plugin_source_is_enough(make_config: MakeConfig, plugins: MagicMock) -> None:
    plugins.sources.return_value = [make_plugin(source_photos=[])]

    Sources(make_config(use_local="0"), plugins, unused_drive).check()


def test_local_source(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    add_photo(tmp_path / "photos", "2024/b.png")
    sources = Sources(make_config(), plugins, unused_drive)

    sources.sync(index)
    sources.sync(index)

    assert ids(index, LOCAL_SOURCE) == 2
    assert "Success! 2 photos, 2 of 2 folders read (full scan)" in caplog.text
    assert "Success! 2 photos, 0 of 2 folders read (incremental scan)" in caplog.text


def test_disabled_source_is_removed(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex, tmp_path: Path
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    Sources(make_config(), plugins, unused_drive).sync(index)
    plugins.sources.return_value = [make_plugin(source_photos=[])]

    Sources(make_config(use_local="0"), plugins, unused_drive).sync(index)

    assert index.count() == 0


def unmounted(make_config: MakeConfig, index: PhotoIndex, tmp_path: Path) -> None:
    """Index two local photos, then empty the folder (a NAS share not mounted)."""
    add_photo(tmp_path / "photos", "a.jpg")
    add_photo(tmp_path / "photos", "2024/b.png")
    Sources(make_config(), MagicMock(sources=list), unused_drive).sync(index)
    (tmp_path / "photos").rename(tmp_path / "share")
    (tmp_path / "photos").mkdir()


UNAVAILABLE = (
    "The local folder photos is missing or empty (not mounted?):"
    " its 2 photos are kept in the index until it is back"
)


def test_unavailable_local_folder(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex, tmp_path: Path
) -> None:
    unmounted(make_config, index, tmp_path)
    sources = Sources(make_config(), plugins, unused_drive)

    with pytest.raises(UpdateError) as error:
        sources.sync(index)

    assert str(error.value) == UNAVAILABLE
    assert ids(index, LOCAL_SOURCE) == 2


def test_unavailable_local_folder_with_other_sources(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    unmounted(make_config, index, tmp_path)
    plugin = make_plugin(source_photos=[Photo("x", "plugin:clock", CREATED)])
    plugins.sources.return_value = [plugin]

    Sources(make_config(), plugins, unused_drive).sync(index)

    assert UNAVAILABLE in caplog.text
    assert caplog.text.count("Success! 2 photos") == 1  # the scan before
    assert (ids(index, LOCAL_SOURCE), ids(index, "plugin:clock")) == (2, 1)


def test_unavailable_local_folder_with_drive(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    unmounted(make_config, index, tmp_path)
    source = DriveSource(fake_drive(), [ROOT], True, ["jpg"])

    Sources(make_config(use_drive="1"), plugins, lambda: source).sync(index)

    assert UNAVAILABLE in caplog.text
    assert ids(index, LOCAL_SOURCE) == 2


def test_index_reports_an_unavailable_local_folder(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex, tmp_path: Path
) -> None:
    unmounted(make_config, index, tmp_path)
    index.remove_source_state(LOCAL_SOURCE, [SETTINGS_KEY])  # a full scan is due
    sources = Sources(make_config(), plugins, unused_drive)

    with pytest.raises(UpdateError) as error:
        sources.index(index)

    assert str(error.value) == UNAVAILABLE
    assert ids(index, LOCAL_SOURCE) == 2


def test_index_lists_drive_before_reporting_the_local_folder(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex, tmp_path: Path
) -> None:
    unmounted(make_config, index, tmp_path)
    index.remove_source_state(LOCAL_SOURCE, [SETTINGS_KEY])
    drive = fake_drive()
    drive.add(photo("p1"))
    source = DriveSource(drive, [ROOT], True, ["jpg"])
    sources = Sources(make_config(use_drive="1"), plugins, lambda: source)

    with pytest.raises(UpdateError, match="missing or empty"):
        sources.index(index)

    assert (ids(index, LOCAL_SOURCE), ids(index, DRIVE_SOURCE)) == (2, 1)


def test_drive_source(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    caplog: pytest.LogCaptureFixture,
) -> None:
    drive = fake_drive()
    drive.add(photo("p1"))
    source = DriveSource(drive, [ROOT], True, ["jpg"])

    Sources(make_config(use_drive="1"), plugins, lambda: source).sync(index)

    assert ids(index, DRIVE_SOURCE) == 1
    assert f"Getting data from Google Drive source (as {ACCOUNT})..." in caplog.text
    assert "Success! 1 photos (full listing)" in caplog.text


def test_drive_changes(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex
) -> None:
    drive = fake_drive()
    source = DriveSource(drive, [ROOT], True, ["jpg"])
    sources = Sources(make_config(use_drive="1"), plugins, lambda: source)
    sources.sync(index)
    drive.add(photo("p1"))

    sources.sync(index)

    assert ids(index, DRIVE_SOURCE) == 1


def test_drive_error_keeps_known_photos(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    caplog: pytest.LogCaptureFixture,
) -> None:
    index.add_photos([Photo("p1", DRIVE_SOURCE, CREATED)])

    def offline() -> DriveSource:
        raise OSError("no network")

    Sources(make_config(use_local="0", use_drive="1"), plugins, offline).sync(index)

    assert "Error getting data from Google Drive source: no network" in caplog.text
    assert ids(index, DRIVE_SOURCE) == 1


def test_plugin_source(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plugin = make_plugin(source_photos=[Photo("x", "plugin:clock", CREATED)])
    plugins.sources.return_value = [plugin]

    Sources(make_config(use_local="0"), plugins, unused_drive).sync(index)

    assert ids(index, "plugin:clock") == 1
    assert "Getting data from plugin 'Clock' source..." in caplog.text


def test_plugin_source_error_keeps_its_photos(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    caplog: pytest.LogCaptureFixture,
) -> None:
    index.add_photos([Photo("x", "plugin:clock", CREATED)])
    photos: list[Photo] = []

    def broken() -> list[Photo]:
        if not photos:
            raise ValueError("broken")
        return photos

    plugin = make_plugin(source_photos=broken)
    plugins.sources.return_value = [plugin]
    sources = Sources(make_config(use_local="0"), plugins, unused_drive)

    sources.sync(index)  # the other sources go on: no error of the photo change

    problem = "Error getting data from plugin 'Clock' source: ValueError('broken')"
    assert problem in caplog.messages
    assert ids(index, "plugin:clock") == 1
    assert ProblemStore().problems()["clock"].problem == problem
    photos.append(Photo("y", "plugin:clock", CREATED))

    sources.sync(index)

    assert ProblemStore().problems() == {}
    assert ids(index, "plugin:clock") == 1


def test_empty_plugin_source_keeps_its_photos(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plugins.sources.return_value = [make_plugin(source_photos=[])]
    sources = Sources(make_config(use_local="0"), plugins, unused_drive)
    sources.sync(index)  # no photos yet: fine
    assert ProblemStore().problems() == {}
    index.add_photos([Photo("x", "plugin:clock", CREATED)])

    sources.sync(index)

    assert ids(index, "plugin:clock") == 1
    assert "listed no photos: its 1 photos are kept in the index" in caplog.text
    assert "clock" in ProblemStore().problems()


def test_drive_source_of_config(make_config: MakeConfig, tmp_path: Path) -> None:
    key = write_key(tmp_path / "drive_key.json")
    config = make_config(
        drive_key_file=str(key),
        drive_folders=f"{FOLDER},https://drive.google.com/drive/folders/{FOLDER}x",
        drive_subfolders="0",
    )

    source = drive_source(config)

    assert source.drive.account == ACCOUNT
    assert source.roots == (FOLDER, f"{FOLDER}x")
    assert not source.recursive
    assert source.extensions == {e.lower() for e in EXTENSIONS}


# ------------------------------------------------------- background indexing


def test_deferred_local_full_scan(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    sources = Sources(make_config(), plugins, unused_drive)

    sources.sync(index, full_scans=False)
    deferred, deferred_count = sources.deferred, ids(index, LOCAL_SOURCE)
    sources.sync(index)  # not deferred: scans

    assert (deferred, deferred_count) == (True, 0)
    assert (sources.deferred, ids(index, LOCAL_SOURCE)) == (False, 1)
    assert (
        "Skipped the local source: its full scan is due and runs in the background"
        " (0 photos indexed so far)" in caplog.text
    )


def test_deferred_drive_listing(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    caplog: pytest.LogCaptureFixture,
) -> None:
    drive = fake_drive()
    drive.add(photo("p1"))
    source = DriveSource(drive, [ROOT], True, ["jpg"])
    sources = Sources(
        make_config(use_local="0", use_drive="1"), plugins, lambda: source
    )

    sources.sync(index, full_scans=False)

    assert sources.deferred
    assert ids(index, DRIVE_SOURCE) == 0
    assert "Skipped the Google Drive source: its full listing is due" in caplog.text


def test_pending_sources(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex, tmp_path: Path
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    drive = fake_drive()
    source = DriveSource(drive, [ROOT], True, ["jpg"])
    sources = Sources(make_config(use_drive="1"), plugins, lambda: source)

    assert sources.pending(index) == [LOCAL_SOURCE, DRIVE_SOURCE]
    sources.index(index)
    assert sources.pending(index) == []


def test_pending_without_a_drive_key(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex
) -> None:
    def no_key() -> DriveSource:
        raise OSError("no key")

    sources = Sources(make_config(use_local="0", use_drive="1"), plugins, no_key)

    assert sources.pending(index) == []  # the photo change reports it


@pytest.fixture
def small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_module, "CHUNK_FOLDERS", 1)
    monkeypatch.setattr(drive_module, "CHUNK_PHOTOS", 1)


@pytest.mark.usefixtures("small_chunks")
def test_index_logs_the_progress(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    add_photo(tmp_path / "photos", "2024/b.jpg")
    drive = fake_drive()
    drive.add(photo("p1"))
    drive.add(photo("p2"))
    source = DriveSource(drive, [ROOT], True, ["jpg"])
    sources = Sources(make_config(use_drive="1"), plugins, lambda: source)

    sources.index(index)
    sources.index(index)

    assert "Full scan of the local source..." in caplog.text
    assert "Local source: 1 folders scanned" in caplog.text
    assert "Success! 2 photos in 2 folders" in caplog.text
    assert "Full listing of the Google Drive source..." in caplog.text
    assert "Google Drive source: 2 photos listed" in caplog.text
    assert "Success! 2 photos" in caplog.text
    assert "The photo index is up to date" in caplog.text  # the second run


def test_index_reports_drive_errors(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex
) -> None:
    drive = fake_drive()
    drive.failure = OSError("offline")
    source = DriveSource(drive, [ROOT], True, ["jpg"])
    sources = Sources(
        make_config(use_local="0", use_drive="1"), plugins, lambda: source
    )

    with pytest.raises(UpdateError, match="Error listing the Google Drive source: "):
        sources.index(index)


# --------------------------------------------------------------------- details


def local_photo(tmp_path: Path, name: str) -> Photo:
    path = tmp_path / "photos" / name
    mtime = datetime.fromtimestamp(path.stat().st_mtime)
    return Photo(f"photos/{name}", LOCAL_SOURCE, mtime)


def test_index_reads_the_details_of_local_photos(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    (tmp_path / "photos" / "2024").mkdir()
    write_photo(tmp_path / "photos" / "2024" / "b.jpg", original="2019:07:01 12:30:00")
    sources = Sources(make_config(), plugins, unused_drive)
    sources.sync(index)
    assert sources.pending(index) == [DETAILS]

    sources.index(index)

    assert index.details(local_photo(tmp_path, "a.jpg")) == Details(None, 8, 6)
    taken = index.details(local_photo(tmp_path, "2024/b.jpg"))
    assert taken == Details(datetime(2019, 7, 1, 12, 30), 40, 30)
    assert "Reading the details of 2 local photos..." in caplog.text
    assert "Success! Details of 2 photos read" in caplog.text
    assert sources.pending(index) == []


@pytest.fixture
def detail_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sources_module, "DETAILS_CHUNK", 1)
    monkeypatch.setattr(sources_module, "DETAILS_LOG", 0)


@pytest.mark.usefixtures("detail_chunks")
def test_index_reads_the_details_after_the_full_scan(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    add_photo(tmp_path / "photos", "b.jpg")
    sources = Sources(make_config(), plugins, unused_drive)
    assert sources.pending(index) == [LOCAL_SOURCE]  # no photos to read yet

    sources.index(index)

    assert "Local source: details of 1 of 2 photos read" in caplog.text
    assert "Local source: details of 2 of 2 photos read" in caplog.text
    assert not index.has_unchecked(LOCAL_SOURCE)


def test_files_gone_since_the_scan_are_left_to_the_next_scan(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex, tmp_path: Path
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    add_photo(tmp_path / "photos", "b.jpg")
    sources = Sources(make_config(), plugins, unused_drive)
    sources.sync(index)
    gone = local_photo(tmp_path, "b.jpg")
    (tmp_path / "photos" / "b.jpg").unlink()

    sources.index(index)

    assert index.details(local_photo(tmp_path, "a.jpg")) is not None
    assert index.details(gone) is None
    sources.sync(index)  # the next scan removes it
    assert sources.pending(index) == []


def test_no_details_while_the_local_folder_is_unavailable(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex, tmp_path: Path
) -> None:
    unmounted(make_config, index, tmp_path)
    sources = Sources(make_config(), plugins, unused_drive)

    assert sources.pending(index) == []
    sources.index(index)
    assert index.count_unchecked(LOCAL_SOURCE) == 2


def test_no_details_of_a_disabled_local_folder(
    make_config: MakeConfig, plugins: MagicMock, index: PhotoIndex, tmp_path: Path
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    Sources(make_config(), plugins, unused_drive).sync(index)
    plugins.sources.return_value = [make_plugin()]
    sources = Sources(make_config(use_local="0"), plugins, unused_drive)

    assert sources.pending(index) == []
    sources.index(index)
    assert index.has_unchecked(LOCAL_SOURCE)


def test_details_asked_of_the_configured_imagemagick(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    asked = []

    def read(path: str, magick: ImageMagick) -> Details:
        asked.append((path, magick.binary, magick.timeout))
        return Details(width=1)

    monkeypatch.setattr(sources_module, "read_details", read)
    sources = Sources(
        make_config(convert_bin_path="/opt/im/convert"), plugins, unused_drive
    )

    sources.index(index)

    assert asked == [("photos/a.jpg", "/opt/im/convert", DETAILS_TIMEOUT)]


def test_run_indexing(
    make_config: MakeConfig, plugins: MagicMock, tmp_path: Path
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    config = make_config()

    run_indexing(config, plugins)

    with PhotoIndex(config.get("photo_db_file")) as index:
        assert ids(index, LOCAL_SOURCE) == 1


def test_run_indexing_once_at_a_time(
    make_config: MakeConfig,
    plugins: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    config = make_config()

    with try_lock(index_lock_file(config)) as free:
        assert free
        run_indexing(config, plugins)

    assert "Another process is updating the photo index" in caplog.text
    assert not Path(config.get("photo_db_file")).exists()


def test_indexing_text(tmp_path: Path) -> None:
    database = tmp_path / "photos.db"
    assert indexing_text(str(database)) == ""  # no index yet
    with PhotoIndex(database) as index:
        assert indexing_text(str(database)) == ""
        index.set_source_state(LOCAL_SOURCE, {PASS_KEY: "x", SEEN_KEY + "a": ""})
        assert indexing_text(str(database)) == "Local: 1 folders"  # first scan
        index.set_source_state(LOCAL_SOURCE, {FOLDER_KEY + "a": "1"})
        # written folders of a first (or other settings') scan are no estimate
        assert indexing_text(str(database)) == "Local: 1 folders"
        index.set_source_state(LOCAL_SOURCE, {SETTINGS_KEY: "x"})
        index.stage(DRIVE_SOURCE, [Photo("p1", DRIVE_SOURCE, CREATED)])

        assert indexing_text(str(database)) == (
            "Local: 1 of about 1 folders, Drive: 1 photos listed"
        )
        index.set_source_state(LOCAL_SOURCE, {SEEN_KEY + "b": ""})  # new folder
        assert indexing_text(str(database)).startswith("Local: 2 folders")
        index.stage("plugin:immich", [Photo("i1", "plugin:immich", CREATED)])
        assert indexing_text(str(database)).endswith(", Plugins: 1 photos listed")


@pytest.mark.parametrize(
    ("done", "total", "text"),
    [
        (5, 10, "Local source: 5 of about 10 folders scanned"),
        (5, None, "Local source: 5 folders scanned"),  # first scan
        (11, 10, "Local source: 11 folders scanned"),  # more than last time
    ],
)
def test_local_progress(
    caplog: pytest.LogCaptureFixture, done: int, total: int | None, text: str
) -> None:
    _local_progress(done, total)

    assert caplog.messages == [text]


def test_indexing_text_of_an_old_index(tmp_path: Path) -> None:
    database = tmp_path / "photos.db"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE photos (id TEXT)")  # no source_state

    assert indexing_text(str(database)) == ""


# ------------------------------------------------------ plugins with changes


def changing_plugin(tmp_path: Path, pages: list[SourceChanges]) -> MagicMock:
    """A plugin with ``source_changes`` answering ``pages`` one after another."""
    answers = iter(pages)

    def changes(token: str | None) -> SourceChanges:
        return next(answers)

    plugin = make_plugin("Immich", source_changes=changes)
    plugin.path = tmp_path
    return plugin


FIRST, SECOND = "t1", "t2"  # where the changes of the plugin go on


def immich(photo_id: str) -> Photo:
    return Photo(photo_id, "plugin:immich", CREATED)


def test_plugin_changes(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    listing = SourceChanges([immich("a"), immich("b")], token=FIRST)
    changes = SourceChanges([immich("c")], ["a"], token=SECOND)
    plugins.sources.return_value = [changing_plugin(tmp_path, [listing, changes])]
    sources = Sources(make_config(use_local="0"), plugins, unused_drive)

    sources.sync(index, full_scans=False)
    assert sources.deferred
    assert sources.pending(index) == ["plugin:immich"]
    assert "Skipped the plugin 'Immich' source: its full listing is due" in caplog.text

    sources.index(index)
    assert "Full listing of plugin 'Immich' source..." in caplog.messages
    assert "Plugin 'Immich' source: 2 photos listed" in caplog.messages
    assert sources.pending(index) == []

    sources.sync(index, full_scans=False)
    assert "Success! 2 photos (2 changes)" in caplog.messages
    assert ids(index, "plugin:immich") == 2


def test_plugin_listing_in_the_photo_change(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    listing = SourceChanges([immich("a")], token=FIRST)
    plugins.sources.return_value = [changing_plugin(tmp_path, [listing])]

    Sources(make_config(use_local="0"), plugins, unused_drive).sync(index)

    assert "Success! 1 photos (full listing)" in caplog.messages


def test_failed_plugin_listing_doesnt_stop_the_indexing(
    make_config: MakeConfig,
    plugins: MagicMock,
    index: PhotoIndex,
    tmp_path: Path,
) -> None:
    add_photo(tmp_path / "photos", "a.jpg")
    plugin = changing_plugin(tmp_path, [])  # StopIteration: it fails
    plugins.sources.return_value = [plugin]
    sources = Sources(make_config(), plugins, unused_drive)

    with pytest.raises(UpdateError, match="Error listing plugin 'Immich' source"):
        sources.index(index)

    assert ids(index, LOCAL_SOURCE) == 1
    assert index.count_unchecked(LOCAL_SOURCE) == 0  # the details were read
    assert "immich" in ProblemStore().problems()
    plugin.source_changes.side_effect = lambda token: SourceChanges([immich("x")])

    sources.index(index)

    assert ProblemStore().problems() == {}
