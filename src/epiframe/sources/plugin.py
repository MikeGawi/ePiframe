"""The photo source of a plugin with ``source_changes`` (its changes, a token).

Like Google Drive: the photo change applies the changes since the stored token
(in one transaction); the whole listing (no token yet, the plugin's
configuration changed, :class:`~epiframe.plugins.base.ListAgain`, a week passed)
is left to the background indexing. Its pages are staged in small transactions
with the token of the next page, so a stopped listing goes on from the last
page; at its end the staged listing becomes the photos of the source in one
transaction. An empty listing while the index has photos of the source keeps
them (:class:`SourceUnavailable`: an unreachable server is not "all photos
removed").
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from epiframe.photos.index import PhotoIndex
from epiframe.plugins.base import CONFIG_FILE, ListAgain, Plugin

FULL_SCAN_INTERVAL = timedelta(days=7)
TOKEN_KEY = "changes:token"  # noqa: S105 (not a password)
SETTINGS_KEY = "scan:settings"  # of the last whole listing
FULL_SCAN_KEY = "scan:full"
RELIST_KEY = "scan:relist"  # the plugin asked for a whole listing
LISTING_KEY = "scan:listing"  # the next page of a running whole listing
LISTING_SETTINGS_KEY = "scan:listing-settings"

# progress of a whole listing: photos listed
Progress = Callable[[int], None]


class SourceUnavailable(Exception):
    """The whole listing of the source is empty while the index has its photos."""


@dataclass(frozen=True)
class SyncResult:
    changes: int  # photos changed or removed by the changes
    photos: int  # photos of the source after the synchronization
    full: bool
    deferred: bool = False  # a whole listing is due: nothing was done


def settings_of(plugin: Plugin) -> str:
    """A fingerprint of the plugin's configuration (a change lists it again)."""
    try:
        content = (plugin.path / CONFIG_FILE).read_bytes()
    except OSError:
        content = b""
    return hashlib.sha256(content).hexdigest()


def _unfinished(state: dict[str, str]) -> bool:
    """No listing yet, one stopped midway or one asked for by the plugin."""
    return TOKEN_KEY not in state or bool({RELIST_KEY, LISTING_KEY} & set(state))


class PluginSource:
    """The photos of ``plugin`` in the photo index."""

    def __init__(
        self, plugin: Plugin, full_scan_interval: timedelta = FULL_SCAN_INTERVAL
    ) -> None:
        self.plugin = plugin
        self.source = plugin.source
        self.full_scan_interval = full_scan_interval
        self.settings = settings_of(plugin)

    def sync(
        self,
        index: PhotoIndex,
        now: datetime | None = None,
        *,
        full_scans: bool = True,
        progress: Progress | None = None,
    ) -> SyncResult:
        """Bring the photos of the source in ``index`` up to date; with
        ``full_scans=False`` a due whole listing is left to the background
        indexing (``SyncResult.deferred``)."""
        now = now or datetime.now()
        state = index.source_state(self.source)
        changes, relist = 0, self.full_scan_pending(state, now)
        if not relist:
            changes, relist = self._sync_changes(index, state[TOKEN_KEY])
        if not relist:
            return SyncResult(changes, index.count_source(self.source), False)
        if not full_scans:
            count = index.count_source(self.source)
            return SyncResult(changes, count, full=True, deferred=True)
        self._list(index, state, now, progress)
        return SyncResult(changes, index.count_source(self.source), True)

    def full_scan_pending(self, state: dict[str, str], now: datetime) -> bool:
        """A whole listing is due (or stopped midway)."""
        last = state.get(FULL_SCAN_KEY)
        return (
            _unfinished(state)
            or state.get(SETTINGS_KEY) != self.settings
            or last is None
            or now - datetime.fromisoformat(last) >= self.full_scan_interval
        )

    # ------------------------------------------------------------------ changes

    def _sync_changes(self, index: PhotoIndex, token: str) -> tuple[int, bool]:
        """Apply the changes since ``token`` in one transaction; ``True``: the
        plugin asked for a whole listing (remembered in the state)."""
        count = 0
        with index.batch():
            try:
                while True:
                    page = self.plugin.source_changes(token)
                    index.add_photos(page.photos)
                    index.remove_photos(self.source, page.removed)
                    count += len(page.photos) + len(page.removed)
                    token = page.token
                    index.set_source_state(self.source, {TOKEN_KEY: token})
                    if not page.more:
                        return count, False
            except ListAgain:
                index.set_source_state(self.source, {RELIST_KEY: "1"})
                return count, True

    # ------------------------------------------------------------ whole listing

    def _list(
        self,
        index: PhotoIndex,
        state: dict[str, str],
        now: datetime,
        progress: Progress | None,
    ) -> None:
        token = self._start(index, state)
        listed = 0
        while True:
            page = self.plugin.source_changes(token)
            token = page.token
            with index.batch():  # the page and where the listing goes on
                index.stage(self.source, page.photos)
                if page.more:
                    index.set_source_state(self.source, {LISTING_KEY: token})
            listed += len(page.photos)
            if progress is not None:
                progress(listed)
            if not page.more:
                break
        self._finish(index, token, now)

    def _start(self, index: PhotoIndex, state: dict[str, str]) -> str | None:
        """The token of the listing: of a stopped one with the same settings,
        else ``None`` (a new one)."""
        if LISTING_KEY in state and state.get(LISTING_SETTINGS_KEY) == self.settings:
            return state[LISTING_KEY]
        with index.batch():
            index.clear_listing(self.source)
            index.remove_source_state(self.source, [LISTING_KEY])
            index.set_source_state(self.source, {LISTING_SETTINGS_KEY: self.settings})
        return None

    def _finish(self, index: PhotoIndex, token: str, now: datetime) -> None:
        """Make the staged listing the photos of the source (in one transaction)."""
        if not index.has_listing(self.source) and index.has_photos(self.source):
            with index.batch():
                self._forget_listing(index)
            raise SourceUnavailable(
                f"Plugin '{self.plugin.name}' listed no photos: its"
                f" {index.count_source(self.source)} photos are kept in the index"
            )
        with index.batch():
            index.apply_listing(self.source)
            self._forget_listing(index)
            index.remove_source_state(self.source, [RELIST_KEY])
            index.set_source_state(
                self.source,
                {
                    TOKEN_KEY: token,
                    SETTINGS_KEY: self.settings,
                    FULL_SCAN_KEY: now.isoformat(),
                },
            )

    def _forget_listing(self, index: PhotoIndex) -> None:
        index.clear_listing(self.source)
        index.remove_source_state(self.source, [LISTING_KEY, LISTING_SETTINGS_KEY])
