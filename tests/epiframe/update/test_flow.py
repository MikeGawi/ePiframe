import os
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

from epiframe.core.files import try_lock
from epiframe.core.interval import IntervalMultiplier
from epiframe.core.media_types import EXTENSIONS
from epiframe.photos.index import PhotoIndex
from epiframe.photos.info import PhotoInfo
from epiframe.photos.model import Details, Photo
from epiframe.photos.queue import State
from epiframe.photos.selection import Selection, Sorting
from epiframe.plugins.cadence import CadenceConfig, cadence_file
from epiframe.processing.imagemagick import ImageMagickError
from epiframe.sources.drive import DRIVE_SOURCE, DriveSource
from epiframe.sources.local import LocalSource
from epiframe.update import UpdateError
from epiframe.update import flow as flow_module
from epiframe.update.cadence import Turn
from epiframe.update.fetch import Fetched
from epiframe.update.flow import ATTEMPTS, INDEX_POLL, INDEX_WAIT, Mode, PhotoUpdate
from epiframe.update.pipeline import Pipeline
from epiframe.update.sources import NO_SOURCES, index_lock_file
from epiframe.uploads.queue import KEPT_FOLDER, Options
from tests.epiframe.update.conftest import add_photo, fake_convert, make_plugin
from tests.helpers.fake_drive import FakeDrive, photo

MakeUpdate = Callable[..., PhotoUpdate]
CREATED = datetime(2024, 5, 1)


@pytest.fixture
def make_update(
    make_pipeline: Callable[..., Pipeline], plugins: MagicMock
) -> MakeUpdate:
    def make(mode: Mode = Mode.SHOW, **entries: str) -> PhotoUpdate:
        pipeline = make_pipeline(**entries)
        return PhotoUpdate(pipeline.config, plugins, pipeline, mode)

    return make


@pytest.fixture
def photos(tmp_path: Path) -> list[Path]:
    return [
        add_photo(tmp_path / "photos", "b.jpg", 1_700_000_000),
        add_photo(tmp_path / "photos", "a.jpg", 1_600_000_000),
    ]


def shown(tmp_path: Path) -> list[str]:
    with PhotoIndex(tmp_path / "photos.db") as index:
        last = index.last_shown()
    return [Path(last.id).name] if last else []


@pytest.mark.usefixtures("photos")
def test_update_shows_the_next_photo(
    make_update: MakeUpdate,
    display: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    update = make_update(sorting="asc")

    update.run()

    assert shown(tmp_path) == ["a.jpg"]
    display.show.assert_called_once_with(Path("photo.bmp"))
    assert Path("origphoto.jpg").exists()
    for message in ("Checking sources...", "Found 2 photos", "Filtered 2 photos"):
        assert message in caplog.messages

    make_update(sorting="asc").run()

    assert shown(tmp_path) == ["b.jpg"]


@pytest.mark.usefixtures("photos")
def test_test_mode_doesnt_show(
    make_update: MakeUpdate, display: MagicMock, tmp_path: Path
) -> None:
    make_update(Mode.PREPARE, sorting="asc").run()

    assert shown(tmp_path) == ["a.jpg"]
    assert Path("photo.bmp").exists()
    display.show.assert_not_called()


@pytest.mark.usefixtures("photos")
def test_no_skip_mode_keeps_the_photo(
    make_update: MakeUpdate, display: MagicMock, tmp_path: Path, magick: MagicMock
) -> None:
    magick.comment.return_value = "Frame 3"

    make_update(Mode.NO_SKIP).run()

    assert shown(tmp_path) == []
    assert not Path("time").exists()  # no multiplier
    display.show.assert_not_called()


@pytest.mark.usefixtures("photos")
def test_random_order(make_update: MakeUpdate, tmp_path: Path) -> None:
    make_update(randomize="1").run()
    first = shown(tmp_path)
    make_update(randomize="1").run()

    assert sorted(first + shown(tmp_path)) == ["a.jpg", "b.jpg"]


def test_no_sources(make_update: MakeUpdate) -> None:
    with pytest.raises(UpdateError, match=NO_SOURCES):
        make_update(use_local="0").run()


def test_no_photos(make_update: MakeUpdate) -> None:
    with pytest.raises(UpdateError, match="No photos in sources!"):
        make_update().run()


@pytest.mark.usefixtures("photos")
def test_no_photos_after_filtering(make_update: MakeUpdate) -> None:
    with pytest.raises(UpdateError, match="No photos after filtering!"):
        make_update(photos_from="2030-01-01 00:00:00").run()


@pytest.mark.usefixtures("photos")
def test_broken_filtering(make_update: MakeUpdate) -> None:
    update = make_update(sorting="sideways")  # not verified

    with pytest.raises(UpdateError, match="Error parsing configured filtering"):
        update.run()


def test_photo_removed_meanwhile(make_update: MakeUpdate) -> None:
    index: MagicMock = MagicMock(spec=PhotoIndex)
    index.next_photo.return_value = None
    index.new_photo.return_value = None

    with pytest.raises(UpdateError, match="No photos after filtering!"):
        make_update()._next(index, Turn(Selection()), None)


def test_failed_photo_is_skipped(
    make_update: MakeUpdate,
    photos: list[Path],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    update = make_update(sorting="asc")
    with PhotoIndex(tmp_path / "photos.db") as index:
        update.sources.sync(index)
    photos[1].unlink()  # a.jpg is in the index, but gone: b.jpg is shown
    update.sources.sync = lambda index, **_: None  # type: ignore[method-assign]

    update.run()

    assert shown(tmp_path) == ["b.jpg"]
    assert "Retrying with the new photo..." in caplog.messages
    assert any("File was not retrieved" in message for message in caplog.messages)


@pytest.mark.usefixtures("photos")
def test_no_photo_retrieved(
    make_update: MakeUpdate, monkeypatch: pytest.MonkeyPatch, display: MagicMock
) -> None:
    update = make_update()
    monkeypatch.setattr(
        update.fetcher, "fetch", MagicMock(side_effect=OSError("disk error"))
    )

    with pytest.raises(UpdateError, match=f"No photo retrieved in {ATTEMPTS}"):
        update.run()

    assert update.fetcher.fetch.call_count == ATTEMPTS  # type: ignore[attr-defined]
    display.show.assert_not_called()


# ------------------------------------------------------------- broken photos


def breaking(magick: MagicMock, *contents: bytes) -> None:
    """The conversion of the photos with these contents fails."""

    def convert(source: str, target: str, *arguments: object) -> None:
        if not contents or Path(source).read_bytes() in contents:
            raise ImageMagickError("corrupt image")
        fake_convert(source, target)

    magick.convert.side_effect = convert


def test_photo_that_cant_be_converted_is_skipped(
    make_update: MakeUpdate,
    photos: list[Path],
    magick: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    photos[1].write_bytes(b"broken")
    os.utime(photos[1], (1_600_000_000, 1_600_000_000))
    breaking(magick, b"broken")

    for conversions in (2, 4, 5):  # the third time a.jpg isn't tried any more
        make_update(sorting="asc").run()
        assert shown(tmp_path) == ["b.jpg"]
        assert magick.convert.call_count == conversions

    assert caplog.text.count("Fail! corrupt image") == 2
    assert caplog.text.count("Skipped, it couldn't be converted") == 1

    photos[1].unlink()  # replaced with a good one
    add_photo(tmp_path / "photos", "a.jpg", 1_650_000_000)
    make_update(sorting="asc").run()
    assert shown(tmp_path) == ["a.jpg"]


@pytest.mark.usefixtures("photos")
def test_wrong_settings_dont_mark_the_photos_as_broken(
    make_update: MakeUpdate, magick: MagicMock, display: MagicMock, tmp_path: Path
) -> None:
    breaking(magick)

    for _ in range(3):
        with pytest.raises(UpdateError, match="corrupt image"):
            make_update(sorting="asc").run()

    # two photos: the third try would be the first photo again
    assert magick.convert.call_count == 3 * 2
    display.show.assert_not_called()
    with PhotoIndex(tmp_path / "photos.db") as index:
        first = index.next_photo(Selection())
        assert first
        assert not index.is_broken(first)


def test_three_conversions_at_most(
    make_update: MakeUpdate, magick: MagicMock, tmp_path: Path
) -> None:
    for number in range(5):
        add_photo(tmp_path / "photos", f"{number}.jpg", 1_700_000_000 + number)
    breaking(magick)

    with pytest.raises(UpdateError, match="corrupt image"):
        make_update().run()

    assert magick.convert.call_count == ATTEMPTS


@pytest.mark.parametrize("randomize", ["0", "1"])
def test_only_broken_photos_are_tried_anyway(
    make_update: MakeUpdate,
    photos: list[Path],
    display: MagicMock,
    randomize: str,
) -> None:
    update = make_update(Mode.NO_SKIP, randomize=randomize)
    with PhotoIndex("photos.db") as index:
        update.sources.sync(index)
        found = [index.next_photo(Selection())]
        found.append(index.next_photo(Selection(), after=found[0]))
        broken = [item for item in found if item is not None]
        other = Photo("c", "Local", datetime(2024, 1, 1))
        for _ in range(2):
            index.converted(other, broken)

    update.run()

    assert Path("photo.bmp").exists()


# ---------------------------------------------------------------- multiplier


@pytest.mark.usefixtures("photos")
def test_multiplier_from_comment(make_update: MakeUpdate, magick: MagicMock) -> None:
    magick.comment.return_value = "Frame 3"

    make_update(Mode.PREPARE).run()

    assert IntervalMultiplier("time").read() == 3
    magick.comment.assert_called_once_with("origphoto.jpg")


@pytest.mark.usefixtures("photos")
def test_old_multiplier_is_removed(make_update: MakeUpdate, magick: MagicMock) -> None:
    IntervalMultiplier("time").save(4)
    magick.comment.side_effect = ImageMagickError("no comment")

    make_update(Mode.PREPARE).run()

    assert IntervalMultiplier("time").read() == 0


@pytest.mark.usefixtures("photos")
def test_multiplier_disabled(make_update: MakeUpdate, magick: MagicMock) -> None:
    IntervalMultiplier("time").save(4)

    make_update(Mode.PREPARE, interval_mult="0").run()

    assert IntervalMultiplier("time").read() == 4
    magick.comment.assert_not_called()


def test_drive_photo(
    make_update: MakeUpdate, magick: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    drive = FakeDrive()
    drive.files["p1"] = photo("p1")
    drive.descriptions["p1"] = "Frame 2"
    created: list[object] = []

    def drive_source(config: object) -> DriveSource:
        created.append(config)
        return DriveSource(drive, ["root"], True, ["jpg"])

    monkeypatch.setattr(flow_module, "drive_source", drive_source)
    update = make_update(Mode.PREPARE, use_local="0", use_drive="1")
    update.sources.sync = lambda index, **_: None  # type: ignore[method-assign]
    with PhotoIndex("photos.db") as index:
        index.add_photos([Photo("p1", DRIVE_SOURCE, datetime(2024, 5, 1))])

    update.run()

    assert Path("origphoto.jpg").read_bytes() == b"p1"
    assert IntervalMultiplier("time").read() == 2  # the Drive description
    magick.comment.assert_not_called()
    assert update.drive() is update.drive()
    assert len(created) == 1


def test_photo_info_of_the_drive_photo(
    make_update: MakeUpdate, monkeypatch: pytest.MonkeyPatch
) -> None:
    drive = FakeDrive()
    drive.files["p1"] = photo("p1")
    drive.descriptions["p1"] = "Frame 2 Beach"
    monkeypatch.setattr(
        flow_module,
        "drive_source",
        lambda config: DriveSource(drive, ["root"], True, ["jpg"]),
    )
    update = make_update(
        Mode.PREPARE,
        use_local="0",
        use_drive="1",
        show_photo_info="1",
        info_caption="1",
    )
    update.sources.sync = lambda index, **_: None  # type: ignore[method-assign]
    taken = datetime(2023, 8, 1, 9)
    with PhotoIndex("photos.db") as index:
        details = Details(taken, 40, 30)
        index.add_photos([Photo("p1", DRIVE_SOURCE, datetime(2024, 5, 1), details)])

    update.run()

    assert update.pipeline.stored_info() == PhotoInfo(
        taken, caption="Beach", source="Google Drive"
    )


# ------------------------------------------------------- background indexing


def deferring(update: PhotoUpdate) -> PhotoUpdate:
    update.defer_full_scans = True  # the service's photo change
    return update


@pytest.mark.usefixtures("photos")
def test_service_update_waits_for_the_first_photos(
    make_update: MakeUpdate, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    update = deferring(make_update(Mode.PREPARE, sorting="asc"))
    waits: list[float] = []

    def background_indexing(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 2:  # its first batch is written meanwhile
            with PhotoIndex("photos.db") as index:
                LocalSource("photos", True, EXTENSIONS).sync(index)

    update.sleep = background_indexing

    update.run()

    assert waits == [INDEX_POLL, INDEX_POLL]
    assert shown(tmp_path) == ["a.jpg"]
    assert "Waiting for the first photos of the background indexing..." in caplog.text


@pytest.mark.usefixtures("photos")
def test_service_update_gives_up_waiting(make_update: MakeUpdate) -> None:
    update = deferring(make_update(Mode.PREPARE))
    waits: list[float] = []
    update.sleep = waits.append

    with pytest.raises(UpdateError, match="No photos in sources!"):
        update.run()

    assert sum(waits) == INDEX_WAIT


@pytest.mark.usefixtures("photos")
def test_update_leaves_full_scans_to_a_running_indexing(
    make_update: MakeUpdate, tmp_path: Path
) -> None:
    update = make_update(Mode.PREPARE)
    update.sleep = lambda seconds: None

    with (
        try_lock(index_lock_file(update.config)),
        pytest.raises(UpdateError, match="No photos in sources!"),
    ):
        update.run()

    assert update.sources.deferred


# ------------------------------------------------------------------- cadence


@pytest.mark.usefixtures("photos")
def test_picture_of_a_plugin_between_the_photos(
    make_update: MakeUpdate,
    plugins: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    star = add_photo(tmp_path / "stars", "star.png")
    plugin = make_plugin(
        "Stars", source_photos=[Photo(str(star), "plugin:stars", CREATED)]
    )
    plugin.path = tmp_path / "plugins" / "stars"
    plugin.path.mkdir(parents=True)
    config = CadenceConfig(cadence_file(plugin))
    config.set("cadence", "between")
    config.set("every_photos", "1")
    config.save()
    plugins.sources.return_value = [plugin]
    turns = []
    for _ in range(4):
        caplog.clear()
        make_update(Mode.PREPARE, sorting="asc").run()
        turns.append("The turn of the plugin source: plugin:stars" in caplog.messages)

    assert turns == [False, True, False, True]
    assert shown(tmp_path) == ["b.jpg"]  # the usual order went on: a, (star), b


# ------------------------------------------------------------- prefetch queue


def album_plugin(plugins: MagicMock, tmp_path: Path, fetch: object) -> MagicMock:
    """A plugin source of two photos whose files it fetches (as from a server)."""
    photos = [Photo(f"{name}.jpg", "plugin:album", CREATED) for name in "pq"]
    plugin = make_plugin("Album", source_photos=photos, fetch_photo=fetch)
    plugin.path = tmp_path / "plugins" / "album"
    plugin.cache_photos = True
    plugins.sources.return_value = [plugin]
    plugins.source_of.side_effect = lambda photo: (
        plugin if photo.source == "plugin:album" else None
    )
    return plugin


def server(photo: Photo, directory: Path, name: str) -> Path:
    path = directory / f"{name}.jpg"
    Image.new("RGB", (8, 6), "blue").save(path)
    return path


@pytest.mark.usefixtures("photos")
def test_the_queued_photo_is_shown(
    make_update: MakeUpdate, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    update = make_update(Mode.PREPARE, sorting="desc")
    with PhotoIndex(tmp_path / "photos.db") as index:
        update.sources.sync(index)
        a_jpg = next(photo for photo in PHOTOS_OF(index) if photo.id.endswith("a.jpg"))
        index.enqueue(a_jpg, State.READY)  # not the next one in order

    update.run()

    assert shown(tmp_path) == ["a.jpg"]
    with PhotoIndex(tmp_path / "photos.db") as index:
        assert index.queued() == []
        assert index.on_frame() == a_jpg


def PHOTOS_OF(index: PhotoIndex) -> list[Photo]:
    first = index.next_photo(Selection(sorting=Sorting.ASC))
    second = index.next_photo(Selection(sorting=Sorting.ASC), after=first)
    return [photo for photo in (first, second) if photo is not None]


def test_shown_again_from_the_pool_offline(
    make_update: MakeUpdate,
    plugins: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    album_plugin(plugins, tmp_path, OSError("no network"))
    update = make_update(Mode.PREPARE, use_local="0")
    with PhotoIndex(tmp_path / "photos.db") as index:
        update.sources.sync(index)
        photo = Photo("p.jpg", "plugin:album", CREATED)
        entry = index.enqueue(photo, State.PENDING)
        Path("cache").mkdir(exist_ok=True)
        server(photo, Path("cache"), "photo_1")
        index.set_ready(entry, "cache/photo_1.jpg", "", 1)
        index.set_shown(entry)

    update.run()

    assert "No new photo can be got: one shown before again" in caplog.text
    with PhotoIndex(tmp_path / "photos.db") as index:
        assert index.last_shown() is None  # the order and the cycle not touched
        assert index.on_frame() == photo


@pytest.mark.usefixtures("photos")
def test_a_local_photo_offline(
    make_update: MakeUpdate,
    plugins: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    album_plugin(plugins, tmp_path, OSError("no network"))
    update = make_update(Mode.PREPARE, prefetch_photos="0")
    monkeypatch_only_album(update)

    update.run()

    assert "Trying a local photo..." in caplog.messages
    assert shown(tmp_path) in (["a.jpg"], ["b.jpg"])


def monkeypatch_only_album(update: PhotoUpdate) -> None:
    """The usual photos: of the album only (the local ones are the fallback)."""
    plain = update._selection

    def album_only(index: PhotoIndex) -> Selection:
        return replace(plain(index), sources=frozenset({"plugin:album"}))

    update._selection = album_only  # type: ignore[method-assign]


def test_no_local_photo_offline(
    make_update: MakeUpdate, plugins: MagicMock, tmp_path: Path
) -> None:
    album_plugin(plugins, tmp_path, OSError("no network"))
    update = make_update(Mode.PREPARE, prefetch_photos="0")  # an empty local folder

    with pytest.raises(UpdateError, match=f"No photo retrieved in {ATTEMPTS}"):
        update.run()


def test_a_queued_photo_that_cant_be_converted(
    make_update: MakeUpdate,
    plugins: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    album_plugin(plugins, tmp_path, server)
    update = make_update(Mode.PREPARE, use_local="0")
    with PhotoIndex(tmp_path / "photos.db") as index:
        update.sources.sync(index)
        for name in "pq":
            photo = Photo(f"{name}.jpg", "plugin:album", CREATED)
            entry = index.enqueue(photo, State.PENDING)
            Path("cache").mkdir(exist_ok=True)
            server(photo, Path("cache"), f"photo_{entry}")
            index.set_ready(entry, f"cache/photo_{entry}.jpg", "", 1)
    prepare = update.pipeline.prepare
    calls: list[Photo] = []

    def first_fails(original: Path, photo: Photo, info: PhotoInfo | None) -> None:
        calls.append(photo)
        if len(calls) == 1:
            raise UpdateError("broken file")
        prepare(original, photo, info)

    monkeypatch.setattr(update.pipeline, "prepare", first_fails)

    update.run()

    assert [photo.id for photo in calls] == ["p.jpg", "q.jpg"]
    with PhotoIndex(tmp_path / "photos.db") as index:
        assert [entry.photo.id for entry in index.pooled()] == ["q.jpg"]
    assert not Path("cache/photo_1.jpg").exists()


@pytest.mark.usefixtures("photos")
def test_no_skip_leaves_the_frame_photo(
    make_update: MakeUpdate, tmp_path: Path
) -> None:
    make_update(Mode.NO_SKIP).run()

    with PhotoIndex(tmp_path / "photos.db") as index:
        assert index.on_frame() is None


# ------------------------------------------------------------- previous photo


def test_no_photo_to_go_back_to(make_update: MakeUpdate) -> None:
    with pytest.raises(UpdateError, match=flow_module.NO_PREVIOUS):
        make_update().previous()


@pytest.mark.usefixtures("photos")
def test_previous_photo(
    make_update: MakeUpdate, display: MagicMock, tmp_path: Path, magick: MagicMock
) -> None:
    make_update(sorting="asc").run()
    make_update(sorting="asc").run()
    display.reset_mock()
    magick.comment.return_value = "Frame 2"

    make_update(sorting="asc", interval_mult="1").previous()

    with PhotoIndex(tmp_path / "photos.db") as index:
        on_frame = index.on_frame()
        assert on_frame is not None
        assert Path(on_frame.id).name == "a.jpg"
        assert index.previous(on_frame) is None  # nothing before it
    assert shown(tmp_path) == ["b.jpg"]  # the order goes on from it
    display.show.assert_called_once_with(Path("photo.bmp"))
    assert Path("time").read_text().strip() == "2"  # its hot word

    make_update(sorting="asc").run()
    assert shown(tmp_path) == ["a.jpg"]


@pytest.mark.usefixtures("photos")
def test_previous_photo_from_the_pool(
    make_update: MakeUpdate, display: MagicMock, tmp_path: Path
) -> None:
    make_update(sorting="asc").run()
    make_update(sorting="asc").run()
    display.reset_mock()
    update = make_update(Mode.PREPARE)
    update.queue.pooled_file = MagicMock(  # type: ignore[method-assign]
        return_value=Fetched(Path("pooled.jpg"), "")
    )
    update.pipeline.prepare = MagicMock()  # type: ignore[method-assign]

    update.previous()

    update.pipeline.prepare.assert_called_once()
    assert update.pipeline.prepare.call_args.args[0] == Path("pooled.jpg")
    display.show.assert_not_called()


@pytest.mark.usefixtures("photos")
def test_previous_photo_not_retrieved(
    make_update: MakeUpdate, photos: list[Path]
) -> None:
    make_update(sorting="asc").run()
    make_update(sorting="asc").run()
    photos[1].unlink()  # a.jpg

    with pytest.raises(UpdateError, match="The photo shown before wasn't retrieved"):
        make_update(sorting="asc").previous()


# ------------------------------------------------------------------- uploads

NOW = datetime(2026, 12, 26, 10, 0).astimezone()


def uploading(update: PhotoUpdate) -> PhotoUpdate:
    update.now = lambda: NOW
    return update


@pytest.mark.usefixtures("photos")
def test_upload_before_the_photos_of_the_library(
    make_update: MakeUpdate, display: MagicMock, tmp_path: Path
) -> None:
    update = uploading(make_update(show_photo_info="1", info_caption="1"))
    update.uploads.add(b"JPEG", "jpg", Options("2h", caption="Party"), "Bob")

    update.run()

    upload = update.uploads.shown()
    assert upload is not None
    assert upload.until == (NOW + timedelta(hours=2)).timestamp()
    assert Path("origphoto.jpg").read_bytes() == b"JPEG"
    with PhotoIndex(tmp_path / "photos.db") as index:
        assert index.last_shown() is None  # the order of the library stays
    info = update.pipeline.stored_info()
    assert (info.caption, info.source) == ("Party", "Uploaded by Bob")
    display.show.assert_called_once_with(Path("photo.bmp"))


@pytest.mark.usefixtures("photos")
def test_library_after_the_uploads(make_update: MakeUpdate, tmp_path: Path) -> None:
    update = uploading(make_update(sorting="asc"))
    update.uploads.add(b"JPEG", "jpg", Options())
    update.run()

    update.run()

    assert update.uploads.shown() is None
    assert list(update.uploads.folder.glob("upload-*")) == []
    assert shown(tmp_path) == ["a.jpg"]
    assert update.pipeline.stored_info().source == "Local folder"


@pytest.mark.usefixtures("photos")
def test_upload_without_sender(make_update: MakeUpdate) -> None:
    update = uploading(make_update(Mode.PREPARE))
    update.uploads.add(b"JPEG", "jpg", Options())

    update.run()

    assert update.pipeline.stored_info().source == "Uploaded"


@pytest.mark.usefixtures("photos")
def test_upload_that_cant_be_converted(
    make_update: MakeUpdate,
    magick: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    update = uploading(make_update(sorting="asc"))
    update.uploads.add(b"broken", "jpg", Options())
    failures = iter([ImageMagickError("broken")])

    def convert(source: str, target: str, *arguments: object) -> None:
        error = next(failures, None)
        if error:
            raise error
        fake_convert(source, target)

    magick.convert.side_effect = convert

    update.run()

    assert any("The uploaded photo can't be shown" in m for m in caplog.messages)
    assert update.uploads.shown() is None
    assert shown(tmp_path) == ["a.jpg"]  # a photo of the library instead


@pytest.mark.usefixtures("photos")
def test_upload_without_its_file(
    make_update: MakeUpdate, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    update = uploading(make_update(sorting="asc"))
    update.uploads.add(b"JPEG", "jpg", Options())
    for path in update.uploads.folder.glob("upload-*"):
        path.unlink()

    update.run()

    assert any("No file of the upload" in message for message in caplog.messages)
    assert shown(tmp_path) == ["a.jpg"]


@pytest.mark.usefixtures("photos")
def test_test_mode_leaves_the_uploads(make_update: MakeUpdate) -> None:
    update = make_update(Mode.NO_SKIP)
    update.uploads.add(b"JPEG", "jpg", Options())

    update.run()

    assert len(update.uploads.waiting()) == 1


@pytest.mark.usefixtures("photos")
def test_kept_upload_is_a_photo_of_the_library(
    make_update: MakeUpdate, tmp_path: Path
) -> None:
    update = uploading(make_update(new_photos_first="1"))
    update.run()  # the library is indexed
    update.uploads.add(b"JPEG", "jpg", Options(keep=True))

    update.run()

    (kept,) = (tmp_path / "photos" / KEPT_FOLDER).iterdir()
    assert kept.name.startswith("20261226-100000-")
    assert kept.read_bytes() == b"JPEG"
    with PhotoIndex(tmp_path / "photos.db") as index:
        photo = Photo(os.path.join("photos", KEPT_FOLDER, kept.name), "Local", NOW)
        assert index.is_shown(photo)  # not shown again as a new photo
        assert index.on_frame() == photo


@pytest.mark.usefixtures("photos")
def test_kept_without_subfolders(make_update: MakeUpdate, tmp_path: Path) -> None:
    update = uploading(make_update(local_subfolders="0"))
    update.uploads.add(b"JPEG", "png", Options(keep=True))

    update.run()

    assert [path.suffix for path in (tmp_path / "photos").glob("2026*")] == [".png"]


def test_not_kept_without_the_local_source(
    make_update: MakeUpdate, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    update = uploading(make_update(use_local="0"))
    update.sources.sync = lambda index, **_: None  # type: ignore[method-assign]
    update.uploads.add(b"JPEG", "jpg", Options(keep=True))

    update.run()

    assert "The uploaded photo isn't kept: the local source is off" in caplog.messages
    assert not (tmp_path / "photos" / KEPT_FOLDER).exists()


@pytest.mark.usefixtures("photos")
def test_not_kept_in_a_read_only_folder(
    make_update: MakeUpdate, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    update = uploading(make_update())
    (tmp_path / "photos" / KEPT_FOLDER).write_text("a file, not a folder")
    update.uploads.add(b"JPEG", "jpg", Options(keep=True))

    update.run()

    assert any("isn't kept in the local folder" in m for m in caplog.messages)
    assert update.uploads.shown() is not None  # shown anyway


@pytest.mark.usefixtures("photos")
def test_kept_while_the_sources_fail(
    make_update: MakeUpdate, caplog: pytest.LogCaptureFixture
) -> None:
    update = uploading(make_update())

    def fail(index: PhotoIndex, **_: object) -> None:
        raise UpdateError("The local folder is missing")

    update.sources.sync = fail  # type: ignore[method-assign]
    update.uploads.add(b"JPEG", "jpg", Options(keep=True))

    update.run()

    assert "The sources couldn't be checked: The local folder is missing" in (
        caplog.messages
    )
    assert update.uploads.shown() is not None


@pytest.mark.usefixtures("photos")
def test_previous_photo_after_an_upload(make_update: MakeUpdate) -> None:
    update = uploading(make_update(Mode.PREPARE, sorting="asc"))
    update.run()
    update.run()
    update.uploads.add(b"JPEG", "jpg", Options())
    update.run()

    update.previous()

    assert update.uploads.shown() is None


def test_source_names_of_the_plugins(
    make_update: MakeUpdate, plugins: MagicMock
) -> None:
    clock = make_plugin("Immich")
    clock.source = "plugin_immich_ePiframe"
    plugins.sources.return_value = [clock]
    update = make_update()

    assert (
        update._source_name(Photo("1", "plugin_immich_ePiframe", CREATED)) == "Immich"
    )
    assert update._source_name(Photo("1", DRIVE_SOURCE, CREATED)) == "Google Drive"
    assert update._source_name(Photo("1", "plugin_gone", CREATED)) == "plugin_gone"
