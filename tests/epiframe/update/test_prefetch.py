from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from epiframe.config.manager import ConfigManager
from epiframe.core.files import try_lock
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.photos.queue import State
from epiframe.photos.selection import Selection
from epiframe.plugins.cadence import CadenceConfig, cadence_file
from epiframe.sources.drive import DRIVE_SOURCE, Download
from epiframe.update import prefetch as prefetch_module
from epiframe.update.fetch import Originals
from epiframe.update.prefetch import (
    FILE_PREFIX,
    LOCK_FILE,
    POOL_PHOTOS,
    Prefetch,
    queue_selection,
    run_prefetch,
)
from tests.epiframe.update.conftest import MakeConfig, make_plugin

CREATED = datetime(2024, 5, 1)
ALBUM = "plugin:album"
ALBUM_PHOTOS = [Photo(f"{name}.jpg", ALBUM, CREATED) for name in "abcdefg"]
LOCAL_PHOTOS = [Photo(f"photos/{name}.jpg", "Local", CREATED) for name in "xyz"]

MakePrefetch = Callable[..., Prefetch]


def write_photo(photo: Photo, directory: Path, name: str) -> Path:
    path = directory / f"{name}.jpg"
    path.write_bytes(b"photo " + photo.id.encode())
    return path


@pytest.fixture
def album(plugins: MagicMock) -> MagicMock:
    """A plugin source that fetches its files (as from a server)."""
    plugin = make_plugin("Album", source_photos=[], fetch_photo=write_photo)
    plugin.cache_photos = True
    plugins.sources.return_value = [plugin]
    plugins.source_of.side_effect = lambda photo: (
        plugin if photo.source == ALBUM else None
    )
    return plugin


@pytest.fixture
def make_prefetch(
    make_config: MakeConfig, plugins: MagicMock, magick: MagicMock
) -> MakePrefetch:
    def make(photos: list[Photo] = ALBUM_PHOTOS, **entries: str) -> Prefetch:
        config = make_config(**entries)
        with PhotoIndex(config.get("photo_db_file")) as index:
            for source in {photo.source for photo in photos}:
                index.replace_source(
                    source, [photo for photo in photos if photo.source == source]
                )
        return Prefetch(config, plugins, Originals(config, magick))

    return make


def config_of(prefetch: Prefetch) -> ConfigManager:
    assert isinstance(prefetch.config, ConfigManager)
    return prefetch.config


def index_of(prefetch: Prefetch) -> PhotoIndex:
    return PhotoIndex(prefetch.config.get("photo_db_file"))


def shown_on_frame(index: PhotoIndex, photo: Photo) -> None:
    """``photo`` shown by a photo change."""
    index.mark_shown(photo, Selection())
    index.set_on_frame(photo)


def queued(prefetch: Prefetch) -> list[str]:
    with index_of(prefetch) as index:
        return [entry.photo.id for entry in index.queued()]


@pytest.mark.usefixtures("album")
def test_files_fetched_ahead(make_prefetch: MakePrefetch) -> None:
    prefetch = make_prefetch()

    assert prefetch.run() == 5

    assert queued(prefetch) == ["a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg"]
    with index_of(prefetch) as index:
        entry = index.queued()[0]
    assert entry.state is State.READY
    assert entry.path is not None
    assert Path(entry.path).read_bytes() == b"photo a.jpg"
    assert Path(entry.path).parent == Path("cache")
    assert entry.size == len(b"photo a.jpg")
    assert prefetch.run() == 0  # full


@pytest.mark.usefixtures("album")
def test_the_queue_follows_the_photo_on_the_frame(make_prefetch: MakePrefetch) -> None:
    prefetch = make_prefetch(prefetch_photos="2")
    with index_of(prefetch) as index:
        shown_on_frame(index, ALBUM_PHOTOS[5])

    prefetch.run()

    assert queued(prefetch) == ["g.jpg", "a.jpg"]  # around the end


def test_local_photos_are_queued_without_files(make_prefetch: MakePrefetch) -> None:
    prefetch = make_prefetch(LOCAL_PHOTOS, prefetch_photos="5")

    prefetch.run()

    with index_of(prefetch) as index:
        entries = index.queued()
    assert [entry.photo for entry in entries] == LOCAL_PHOTOS  # not more than there are
    assert {(entry.state, entry.path) for entry in entries} == {(State.READY, None)}
    assert not list(Path("cache").glob(f"{FILE_PREFIX}*"))


def test_new_pictures_are_not_cached(
    make_prefetch: MakePrefetch, album: MagicMock
) -> None:
    album.cache_photos = False
    prefetch = make_prefetch(prefetch_photos="1")

    prefetch.run()

    with index_of(prefetch) as index:
        assert index.queued()[0].path is None
    album.fetch_photo.assert_not_called()


def test_google_drive_files(make_prefetch: MakePrefetch, plugins: MagicMock) -> None:
    drive = MagicMock()

    def download(photo: Photo, directory: str, name: str) -> Download:
        path = Path(directory, f"{name}.jpg")
        path.write_bytes(b"drive")
        return Download(path, "#2x")

    drive.download.side_effect = download
    photos = [Photo("file1", DRIVE_SOURCE, CREATED)]
    prefetch = make_prefetch(photos, prefetch_photos="1")
    prefetch.fetcher.drive = lambda: drive

    prefetch.run()

    with index_of(prefetch) as index:
        entry = index.queued()[0]
    assert entry.description == "#2x"
    assert entry.path == "cache/photo_1.jpg"


@pytest.mark.usefixtures("album")
def test_random_order_never_twice_in_a_row(make_prefetch: MakePrefetch) -> None:
    photos = ALBUM_PHOTOS[:2]
    prefetch = make_prefetch(photos, randomize="1", prefetch_photos="5")
    with index_of(prefetch) as index:
        index.set_on_frame(photos[0])

    prefetch.run()

    assert queued(prefetch) == ["b.jpg", "a.jpg"]  # then only b again: none


@pytest.mark.usefixtures("album")
def test_ordered_photo_after_itself(make_prefetch: MakePrefetch) -> None:
    prefetch = make_prefetch(ALBUM_PHOTOS[:1])
    with index_of(prefetch) as index:
        index.set_on_frame(ALBUM_PHOTOS[0])

    assert prefetch.run() == 0


def test_a_failed_fetch_ends_the_run(
    make_prefetch: MakePrefetch, album: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    album.fetch_photo.side_effect = OSError("no network")
    prefetch = make_prefetch()

    assert prefetch.run() == 0

    assert queued(prefetch) == []
    assert "The photo wasn't prefetched: no network" in caplog.text


def test_shown_while_fetched(make_prefetch: MakePrefetch, album: MagicMock) -> None:
    def shown_meanwhile(photo: Photo, directory: Path, name: str) -> Path:
        with index_of(prefetch) as index:
            index.set_shown(index.queued()[0].entry)  # fetched at the change
        return write_photo(photo, directory, name)

    album.fetch_photo.side_effect = shown_meanwhile
    prefetch = make_prefetch(prefetch_photos="1")

    prefetch.run()

    assert not list(Path("cache").glob(f"{FILE_PREFIX}*"))


@pytest.mark.usefixtures("album")
def test_the_cache_is_full(
    make_prefetch: MakePrefetch,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(prefetch_module, "CACHE_BYTES", 15)
    prefetch = make_prefetch()

    assert prefetch.run() == 2  # 11 bytes each

    assert "The photo cache is full" in caplog.messages


@pytest.mark.usefixtures("album")
def test_one_prefetch_at_a_time(
    make_prefetch: MakePrefetch, caplog: pytest.LogCaptureFixture
) -> None:
    prefetch = make_prefetch()
    Path("cache").mkdir(exist_ok=True)
    with try_lock(Path("cache") / LOCK_FILE):
        assert prefetch.run() == 0

    assert "The prefetch runs already" in caplog.messages


@pytest.mark.usefixtures("album")
def test_what_a_stopped_run_left_is_cleaned(make_prefetch: MakePrefetch) -> None:
    prefetch = make_prefetch(prefetch_photos="1")
    Path("cache").mkdir(exist_ok=True)
    left = Path("cache") / f"{FILE_PREFIX}9.jpg"
    left.write_bytes(b"half")
    with index_of(prefetch) as index:
        index.enqueue(ALBUM_PHOTOS[3], State.PENDING)
        missing = index.enqueue(ALBUM_PHOTOS[4], State.PENDING)
        index.set_ready(missing, "cache/gone.jpg", "", 1)
        index.set_shown(missing)

    prefetch.run()

    assert not left.exists()
    assert queued(prefetch) == ["a.jpg"]
    with index_of(prefetch) as index:
        assert index.pooled() == []


@pytest.mark.usefixtures("album")
def test_entries_the_settings_dont_select(make_prefetch: MakePrefetch) -> None:
    prefetch = make_prefetch(prefetch_photos="2")
    prefetch.run()
    config_of(prefetch).set("photos_to", "2020-01-01 00:00:00")

    prefetch.run()

    assert queued(prefetch) == []
    assert not list(Path("cache").glob(f"{FILE_PREFIX}*"))


@pytest.mark.usefixtures("album")
def test_prefetch_off_empties_the_cache(make_prefetch: MakePrefetch) -> None:
    prefetch = make_prefetch(prefetch_photos="2")
    prefetch.run()
    config_of(prefetch).set("prefetch_photos", "0")

    assert prefetch.run() == 0

    assert queued(prefetch) == []
    assert not list(Path("cache").glob(f"{FILE_PREFIX}*"))


@pytest.mark.usefixtures("album")
def test_the_oldest_pooled_files_go(
    make_prefetch: MakePrefetch, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(prefetch_module, "POOL_PHOTOS", 2)
    prefetch = make_prefetch(prefetch_photos="1")
    paths = []
    for _ in range(4):
        prefetch.run()
        with index_of(prefetch) as index:
            entry = index.queued()[0]
            index.set_shown(entry.entry)
            shown_on_frame(index, entry.photo)
        paths.append(Path(str(entry.path)))
    prefetch.run()

    with index_of(prefetch) as index:
        assert [entry.photo.id for entry in index.pooled()] == ["c.jpg", "d.jpg"]
    assert [path.exists() for path in paths] == [False, False, True, True]
    assert POOL_PHOTOS == 10


@pytest.mark.usefixtures("album")
def test_pool_over_the_size(
    make_prefetch: MakePrefetch, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefetch = make_prefetch(prefetch_photos="1")
    prefetch.run()
    with index_of(prefetch) as index:
        entry = index.queued()[0]
        index.set_shown(entry.entry)
        shown_on_frame(index, entry.photo)
    monkeypatch.setattr(prefetch_module, "CACHE_BYTES", 15)

    prefetch.run()  # its file and the new one: over the size

    with index_of(prefetch) as index:
        assert index.pooled() == []
    assert queued(prefetch) == ["b.jpg"]


def test_cadence_sources_are_not_queued(
    make_config: MakeConfig, plugins: MagicMock, tmp_path: Path
) -> None:
    stars = make_plugin("Stars", source_photos=[])
    stars.path = tmp_path / "plugins" / "stars"
    stars.path.mkdir(parents=True)
    cadence = CadenceConfig(cadence_file(stars))
    cadence.set("cadence", "between")
    cadence.save()
    plugins.sources.return_value = [stars, make_plugin("Art", source_photos=[])]

    selection = queue_selection(make_config(), plugins)

    assert selection.excluded == {"plugin:stars"}


def test_run_prefetch(
    make_config: MakeConfig,
    plugins: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs: list[Prefetch] = []

    def run(self: Prefetch) -> int:
        runs.append(self)
        return 0

    monkeypatch.setattr(Prefetch, "run", run)
    config: ConfigManager = make_config()

    run_prefetch(config, plugins)

    assert runs[0].config is config
    assert runs[0].folder == Path("cache")


@pytest.mark.usefixtures("album")
def test_the_order_goes_on_after_a_cadence_picture(make_prefetch: MakePrefetch) -> None:
    prefetch = make_prefetch(prefetch_photos="1")
    with index_of(prefetch) as index:
        index.mark_shown(ALBUM_PHOTOS[1], Selection())  # the last usual photo
        index.set_on_frame(Photo("star.png", "plugin:stars", CREATED))

    prefetch.run()

    assert queued(prefetch) == ["c.jpg"]


@pytest.mark.usefixtures("album")
def test_new_photos_are_queued_first(make_prefetch: MakePrefetch) -> None:
    prefetch = make_prefetch(prefetch_photos="3")
    new = Photo("new.jpg", ALBUM, datetime.now() - timedelta(days=1))
    with index_of(prefetch) as index:
        index.replace_source(ALBUM, [*ALBUM_PHOTOS, new])  # found after the scan
        shown_on_frame(index, ALBUM_PHOTOS[1])

    prefetch.run()

    # the order goes on from the last usual photo, not from the new one
    assert queued(prefetch) == ["new.jpg", "c.jpg", "d.jpg"]


@pytest.mark.usefixtures("album")
def test_new_photos_first_off(make_prefetch: MakePrefetch) -> None:
    prefetch = make_prefetch(prefetch_photos="2", new_photos_first="0")
    new = Photo("new.jpg", ALBUM, datetime.now() - timedelta(days=1))
    with index_of(prefetch) as index:
        index.replace_source(ALBUM, [*ALBUM_PHOTOS, new])
        shown_on_frame(index, ALBUM_PHOTOS[5])

    prefetch.run()

    assert queued(prefetch) == ["g.jpg", "new.jpg"]
