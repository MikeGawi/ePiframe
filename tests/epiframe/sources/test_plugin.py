from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.photos.selection import Selection
from epiframe.plugins.base import CONFIG_FILE, ListAgain, SourceChanges
from epiframe.sources.plugin import (
    FULL_SCAN_KEY,
    LISTING_KEY,
    RELIST_KEY,
    TOKEN_KEY,
    PluginSource,
    SourceUnavailable,
    SyncResult,
    settings_of,
)

NOW = datetime(2026, 12, 23, 12)
SOURCE = "plugin:album"
CREATED = datetime(2024, 5, 1)
SECOND, THIRD = "changes:1", "changes:2"  # where the changes go on


def photo(photo_id: str) -> Photo:
    return Photo(photo_id, SOURCE, CREATED)


class Stop(Exception):
    """The listing was stopped (the service stopped it, a power cut)."""


class Album:
    """A plugin with ``source_changes``: pages of the whole listing (token
    ``None`` or ``page:<n>``) and changes after the token ``changes:<n>``."""

    name = "Album"
    source = SOURCE

    def __init__(self, path: Path) -> None:
        self.path = path
        self.pages: list[list[str]] = [["a", "b"], ["c"]]
        self.changes: list[SourceChanges] = []
        self.calls: list[str | None] = []
        self.stop_at: str | None = None

    def source_changes(self, token: str | None) -> SourceChanges:
        self.calls.append(token)
        if self.stop_at is not None and token == self.stop_at:
            raise Stop
        if token is None or token.startswith("page:"):
            number = int(token.removeprefix("page:")) if token else 0
            more = number + 1 < len(self.pages)
            following = f"page:{number + 1}" if more else "changes:0"
            photos = [photo(name) for name in self.pages[number]] if self.pages else []
            return SourceChanges(photos, token=following, more=more)
        number = int(token.removeprefix("changes:"))
        if number >= len(self.changes):
            return SourceChanges(token=token)
        return self.changes[number]


@pytest.fixture
def index(tmp_path: Path) -> Iterator[PhotoIndex]:
    with PhotoIndex(tmp_path / "photos.db") as photo_index:
        yield photo_index


@pytest.fixture
def album(tmp_path: Path) -> Album:
    (tmp_path / CONFIG_FILE).write_text("[Album]\nalbums=Holidays\n")
    return Album(tmp_path)


def source(album: Album) -> PluginSource:
    return PluginSource(album)  # type: ignore[arg-type]


def ids(index: PhotoIndex) -> list[str]:
    photo_ids: list[str] = []
    found = index.next_photo(Selection())
    while found and found.id not in photo_ids:
        photo_ids.append(found.id)
        found = index.next_photo(Selection(), after=found)
    return photo_ids


def test_settings_of(album: Album, tmp_path: Path) -> None:
    before = settings_of(album)  # type: ignore[arg-type]
    (tmp_path / CONFIG_FILE).write_text("[Album]\nalbums=Family\n")

    assert settings_of(album) != before  # type: ignore[arg-type]
    assert settings_of(Album(tmp_path / "gone")) == settings_of(  # type: ignore[arg-type]
        Album(tmp_path / "missing")  # type: ignore[arg-type]
    )


def test_first_sync_is_a_whole_listing(album: Album, index: PhotoIndex) -> None:
    progress: list[int] = []

    result = source(album).sync(index, NOW, progress=progress.append)

    assert result == SyncResult(0, 3, full=True)
    assert ids(index) == ["a", "b", "c"]
    assert album.calls == [None, "page:1"]
    assert progress == [2, 3]
    state = index.source_state(SOURCE)
    assert state[TOKEN_KEY] == "changes:0"
    assert state[FULL_SCAN_KEY] == NOW.isoformat()
    assert LISTING_KEY not in state
    assert not index.has_listing(SOURCE)


def test_whole_listing_is_deferred(album: Album, index: PhotoIndex) -> None:
    result = source(album).sync(index, NOW, full_scans=False)

    assert result == SyncResult(0, 0, full=True, deferred=True)
    assert album.calls == []


def test_changes(album: Album, index: PhotoIndex) -> None:
    source(album).sync(index, NOW)
    album.changes = [
        SourceChanges([photo("d")], ["a"], token=SECOND, more=True),
        SourceChanges([photo("b")], token=THIRD),  # changed
    ]
    album.calls.clear()

    result = source(album).sync(index, NOW + timedelta(hours=1), full_scans=False)

    assert result == SyncResult(3, 3, full=False)
    assert ids(index) == ["b", "c", "d"]
    assert album.calls == ["changes:0", "changes:1"]
    assert index.source_state(SOURCE)[TOKEN_KEY] == "changes:2"


def test_failed_changes_write_nothing(album: Album, index: PhotoIndex) -> None:
    source(album).sync(index, NOW)
    album.changes = [SourceChanges([photo("d")], token=SECOND, more=True)]
    album.stop_at = "changes:1"

    with pytest.raises(Stop):
        source(album).sync(index, NOW)

    assert ids(index) == ["a", "b", "c"]
    assert index.source_state(SOURCE)[TOKEN_KEY] == "changes:0"


def test_list_again(album: Album, index: PhotoIndex) -> None:
    source(album).sync(index, NOW)
    album.pages = [["c", "e"]]

    def expired(token: str | None) -> SourceChanges:
        album.source_changes = Album.source_changes.__get__(album)  # type: ignore[method-assign]
        raise ListAgain

    album.source_changes = expired  # type: ignore[method-assign]

    deferred = source(album).sync(index, NOW, full_scans=False)
    assert deferred.deferred
    assert RELIST_KEY in index.source_state(SOURCE)

    result = source(album).sync(index, NOW)

    assert result.full
    assert ids(index) == ["c", "e"]
    assert RELIST_KEY not in index.source_state(SOURCE)


@pytest.mark.parametrize(
    "change", ["settings", "week", "relist", "no token", "listing"]
)
def test_whole_listing_due(
    album: Album, index: PhotoIndex, tmp_path: Path, change: str
) -> None:
    source(album).sync(index, NOW)
    now = NOW
    if change == "settings":
        (tmp_path / CONFIG_FILE).write_text("[Album]\nalbums=Family\n")
    elif change == "week":
        now = NOW + timedelta(days=7)
    elif change == "no token":
        index.remove_source_state(SOURCE, [TOKEN_KEY])
    else:
        key = RELIST_KEY if change == "relist" else LISTING_KEY
        index.set_source_state(SOURCE, {key: "1"})

    assert source(album).full_scan_pending(index.source_state(SOURCE), now)
    assert (
        not source(album).full_scan_pending(
            index.source_state(SOURCE), now - timedelta(days=8)
        )
        or change != "week"
    )


def test_stopped_listing_goes_on(album: Album, index: PhotoIndex) -> None:
    album.pages = [["a"], ["b"], ["c"]]
    album.stop_at = "page:2"

    with pytest.raises(Stop):
        source(album).sync(index, NOW)

    assert ids(index) == []  # nothing until the listing ends
    assert index.source_state(SOURCE)[LISTING_KEY] == "page:2"
    album.stop_at = None
    album.calls.clear()

    source(album).sync(index, NOW)

    assert album.calls == ["page:2"]
    assert ids(index) == ["a", "b", "c"]


def test_stopped_listing_of_other_settings_starts_again(
    album: Album, index: PhotoIndex, tmp_path: Path
) -> None:
    album.stop_at = "page:1"
    with pytest.raises(Stop):
        source(album).sync(index, NOW)
    (tmp_path / CONFIG_FILE).write_text("[Album]\nalbums=Family\n")
    album.stop_at = None
    album.calls.clear()

    source(album).sync(index, NOW)

    assert album.calls == [None, "page:1"]
    assert ids(index) == ["a", "b", "c"]


def test_empty_listing_keeps_the_photos(album: Album, index: PhotoIndex) -> None:
    source(album).sync(index, NOW)
    album.pages = [[]]
    index.set_source_state(SOURCE, {RELIST_KEY: "1"})

    with pytest.raises(SourceUnavailable, match="its 3 photos are kept"):
        source(album).sync(index, NOW)

    assert ids(index) == ["a", "b", "c"]
    state = index.source_state(SOURCE)
    assert RELIST_KEY in state  # listed again later
    assert not index.has_listing(SOURCE)


def test_empty_first_listing(album: Album, index: PhotoIndex) -> None:
    album.pages = [[]]

    result = source(album).sync(index, NOW)

    assert result == SyncResult(0, 0, full=True)
    assert TOKEN_KEY in index.source_state(SOURCE)
