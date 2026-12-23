"""Brings the photo index up to date with the enabled sources.

Full scans of the local folder and full listings of Google Drive take minutes
for big libraries on a Raspberry Pi Zero. The service's photo change
(``epiframe prepare`` with ``BACKGROUND_INDEX_ENV`` set) leaves them to the
background indexing (``epiframe index``, run by the service at a low priority
when one is due) and uses the photos indexed so far; other runs (``epiframe``,
``epiframe test``, ``prepare`` by hand) do them themselves unless the
background indexing is running (``index_lock_file``).

The background indexing also reads the details of the local photos (the time
taken, the size, the place; :mod:`epiframe.photos.details`) after the scans, a
chunk at a time, so a stopped run goes on where it was. It is not done while the
local folder is unavailable (every photo would be checked without details).

A plugin source that fails (or lists no photos while the index has some) keeps
its photos in the index: the error is logged and shown as the plugin's problem
(diagnostics, Home Assistant, Telegram), the other sources go on. A plugin with
``source_changes`` is synchronized like Google Drive
(:mod:`epiframe.sources.plugin`): its whole listing is left to the background
indexing.
"""

import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from functools import cache
from pathlib import Path

from epiframe.config.property import ValueSource
from epiframe.core.files import try_lock
from epiframe.core.logs import get_logger
from epiframe.core.media_types import EXTENSIONS
from epiframe.photos.details import read_details
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.plugins.base import PLUGIN_PREFIX, Plugin
from epiframe.plugins.manager import PluginManager
from epiframe.plugins.problems import ProblemStore
from epiframe.processing.imagemagick import ImageMagick
from epiframe.sources.drive import DRIVE_SOURCE, DriveClient, DriveSource, folder_ids
from epiframe.sources.local import (
    FOLDER_KEY,
    LOCAL_SOURCE,
    PASS_KEY,
    SEEN_KEY,
    SETTINGS_KEY,
    LocalSource,
)
from epiframe.sources.plugin import PluginSource, SourceUnavailable
from epiframe.update import UpdateError

NO_SOURCES = "No photo sources picked! Check the configuration!"
LOCK_SUFFIX = ".lock"  # next to the photo index: held by full scans
# set by the service for its photo changes: its background indexing does the
# full scans (``epiframe prepare`` run by hand does them itself)
BACKGROUND_INDEX_ENV = "EPIFRAME_BACKGROUND_INDEX"
# what the background indexing reads besides the sources' full scans
DETAILS = "photo details"
DETAILS_CHUNK = 50  # photos written in one transaction
# seconds ImageMagick may take for the details of one file (one it can't read
# quickly has none); a chunk stays well within the idle limit of the service
DETAILS_TIMEOUT = 10
DETAILS_LOG = 60  # seconds between the progress lines of the details


def index_lock_file(config: ValueSource) -> str:
    """The lock file of full scans (one process at a time does them)."""
    return config.get("photo_db_file") + LOCK_SUFFIX


log = get_logger("update")


def unavailable_text(source: LocalSource, photos: int) -> str:
    """The error of a missing or empty local folder (``ScanResult.unavailable``)."""
    return (
        f"The local folder {source.directory} is missing or empty (not mounted?):"
        f" its {photos} photos are kept in the index until it is back"
    )


def drive_source(config: ValueSource) -> DriveSource:
    """The Google Drive source of the configuration."""
    return DriveSource(
        DriveClient.from_key_file(config.get("drive_key_file")),
        folder_ids(config.get("drive_folders")),
        bool(config.getint("drive_subfolders")),
        EXTENSIONS,
    )


class Sources:
    """The photo sources of ``config``: local folder, Google Drive, plugins.

    ``drive`` returns the Google Drive source (created once, it is also used to
    download the photo). After :meth:`sync`, ``deferred`` tells whether a full
    scan was left to the background indexing.
    """

    def __init__(
        self,
        config: ValueSource,
        plugins: PluginManager,
        drive: Callable[[], DriveSource],
    ) -> None:
        self.config = config
        self.plugins = plugins
        self.drive = drive
        self.deferred = False

    @property
    def use_local(self) -> bool:
        return bool(self.config.getint("use_local"))

    @property
    def use_drive(self) -> bool:
        return bool(self.config.getint("use_drive"))

    def check(self) -> None:
        """Raise ``UpdateError`` if no source is enabled."""
        if not (self.use_local or self.use_drive or self.plugins.sources()):
            raise UpdateError(NO_SOURCES)

    def sync(self, index: PhotoIndex, *, full_scans: bool = True) -> None:
        """Update ``index``; photos of disabled sources are removed from it.

        ``full_scans=False``: due full scans are left to the background indexing.
        """
        self.deferred = False
        sources = []
        if self.use_local:
            self._sync_local(index, full_scans)
            sources.append(LOCAL_SOURCE)
        if self.use_drive:
            self._sync_drive(index, full_scans)
            sources.append(DRIVE_SOURCE)
        for plugin in self.plugins.sources():
            self._sync_plugin(index, plugin, full_scans)
            sources.append(plugin.source)
        index.keep_sources(sources)

    def local(self) -> LocalSource:
        return LocalSource(
            self.config.get("local_path"),
            bool(self.config.getint("local_subfolders")),
            EXTENSIONS,
        )

    def _sync_local(self, index: PhotoIndex, full_scans: bool) -> None:
        log.info("Getting data from local source...")
        source = self.local()
        result = source.sync(index, full_scans=full_scans)
        if result.unavailable:
            self._unavailable(source, result.photos)
            return
        if result.deferred:
            self._deferred("local source: its full scan", result.photos)
            return
        scan = "full scan" if result.full else "incremental scan"
        log.info(
            f"Success! {result.photos} photos, {result.scanned} of {result.folders} "
            f"folders read ({scan})"
        )

    def _unavailable(self, source: LocalSource, photos: int) -> None:
        """Report the unavailable local folder: an error of the photo change
        when it is the only source, else the other sources go on."""
        message = unavailable_text(source, photos)
        if self.use_drive or self.plugins.sources():
            log.error(message)
            return
        raise UpdateError(message)

    def _deferred(self, what: str, photos: int) -> None:
        self.deferred = True
        log.info(
            f"Skipped the {what} is due and runs in the background"
            f" ({photos} photos indexed so far)"
        )

    def _sync_drive(self, index: PhotoIndex, full_scans: bool) -> None:
        try:
            source = self.drive()
            log.info(
                f"Getting data from Google Drive source (as {source.drive.account})..."
            )
            result = source.sync(index, full_scans=full_scans)
        except Exception as error:
            # e.g. no network: the photos found before are still shown
            log.error(f"Error getting data from Google Drive source: {error}")
            return
        if result.deferred:
            self._deferred("Google Drive source: its full listing", result.photos)
            return
        scan = "full listing" if result.full else f"{result.changes} changes"
        log.info(f"Success! {result.photos} photos ({scan})")

    def _sync_plugin(self, index: PhotoIndex, plugin: Plugin, full_scans: bool) -> None:
        log.info(f"Getting data from plugin '{plugin.name}' source...")
        try:
            if plugin.implements("source_changes"):
                self._sync_changes(index, plugin, full_scans)
            else:
                _replace_photos(index, plugin)
        except Exception as error:
            # e.g. its server can't be reached: the photos found before stay
            _plugin_failed(
                plugin,
                f"Error getting data from plugin '{plugin.name}' source: {error!r}",
            )
            return
        ProblemStore().succeeded(plugin, by_core=True)

    def _sync_changes(
        self, index: PhotoIndex, plugin: Plugin, full_scans: bool
    ) -> None:
        result = PluginSource(plugin).sync(index, full_scans=full_scans)
        if result.deferred:
            self._deferred(
                f"plugin '{plugin.name}' source: its full listing", result.photos
            )
            return
        scan = "full listing" if result.full else f"{result.changes} changes"
        log.info(f"Success! {result.photos} photos ({scan})")

    # ------------------------------------------------------- background indexing

    def pending(self, index: PhotoIndex, now: datetime | None = None) -> list[str]:
        """The sources whose full scan (listing) is due or running, and
        :data:`DETAILS` when local photos wait for their details."""
        now = now or datetime.now()
        checks = (
            (LOCAL_SOURCE, self.use_local, self._local_pending),
            (DRIVE_SOURCE, self.use_drive, self._drive_pending),
            (DETAILS, self.use_local, self._details_pending),
        )
        pending = [name for name, used, due in checks if used and due(index, now)]
        return pending + self._plugins_pending(index, now)

    def _plugins_pending(self, index: PhotoIndex, now: datetime) -> list[str]:
        return [
            plugin.source
            for plugin in self._listed_plugins()
            if PluginSource(plugin).full_scan_pending(
                index.source_state(plugin.source), now
            )
        ]

    def _listed_plugins(self) -> list[Plugin]:
        """The plugin sources with ``source_changes`` (listed in the background)."""
        return [p for p in self.plugins.sources() if p.implements("source_changes")]

    def _details_pending(self, index: PhotoIndex, now: datetime) -> bool:
        return index.has_unchecked(LOCAL_SOURCE) and not self.local().empty()

    def _local_pending(self, index: PhotoIndex, now: datetime) -> bool:
        return self.local().full_scan_pending(index.source_state(LOCAL_SOURCE), now)

    def _drive_pending(self, index: PhotoIndex, now: datetime) -> bool:
        try:
            source = self.drive()
        except Exception:  # no key yet: the photo change reports it
            return False
        return source.full_scan_pending(index.source_state(DRIVE_SOURCE), now)

    def index(self, index: PhotoIndex) -> None:
        """Do the due full scans (``epiframe index``), then read the details of
        the local photos; raise ``UpdateError``.

        An unavailable local folder doesn't stop the Google Drive listing; it is
        raised after it (the service retries the indexing later). A failed plugin
        listing doesn't stop the others nor the details; it is raised at the end.
        """
        pending = self.pending(index)
        if not pending:
            log.info("The photo index is up to date")
        unavailable, failed = self._index_sources(index, pending)
        if unavailable:
            raise UpdateError(unavailable)
        self._index_details(index)
        if failed:
            raise UpdateError("; ".join(failed))

    def _index_sources(
        self, index: PhotoIndex, pending: list[str]
    ) -> tuple[str | None, list[str]]:
        """The due full scans: the error of an unavailable local folder and the
        problems of the failed plugin listings."""
        unavailable = self._index_local(index) if LOCAL_SOURCE in pending else None
        if DRIVE_SOURCE in pending:
            self._index_drive(index)
        return unavailable, self._index_plugins(index, pending)

    def _index_plugins(self, index: PhotoIndex, pending: list[str]) -> list[str]:
        """The due whole listings of the plugins; the problems of failed ones."""
        return [
            problem
            for plugin in self._listed_plugins()
            if plugin.source in pending and (problem := _index_plugin(index, plugin))
        ]

    def _index_local(self, index: PhotoIndex) -> str | None:
        """The full scan of the local folder; the error of an unavailable one."""
        log.info("Full scan of the local source...")
        source = self.local()
        result = source.sync(index, progress=_local_progress)
        if result.unavailable:
            return unavailable_text(source, result.photos)
        log.info(f"Success! {result.photos} photos in {result.folders} folders")
        return None

    def _index_drive(self, index: PhotoIndex) -> None:
        log.info("Full listing of the Google Drive source...")
        try:
            drive = self.drive().sync(index, progress=_drive_progress)
        except Exception as error:
            raise UpdateError(
                f"Error listing the Google Drive source: {error}"
            ) from error
        log.info(f"Success! {drive.photos} photos")

    def _index_details(self, index: PhotoIndex) -> None:
        """Read the details of the unchecked local photos, a chunk at a time; a
        file gone since the scan is left to the next scan."""
        # asked again: the full scan may have found new photos
        if not (self.use_local and self._details_pending(index, datetime.now())):
            return
        total = index.count_unchecked(LOCAL_SOURCE)
        log.info(f"Reading the details of {total} local photos...")
        magick = ImageMagick(self.config.get("convert_bin_path"), DETAILS_TIMEOUT)
        done, after, logged = 0, 0, time.monotonic()
        while chunk := index.unchecked(LOCAL_SOURCE, after, DETAILS_CHUNK):
            after = chunk[-1][0]
            self._store_details(index, chunk, magick)
            done += len(chunk)
            if time.monotonic() - logged >= DETAILS_LOG:
                # also what the service's watchdog of the indexing waits for
                log.info(f"Local source: details of {done} of {total} photos read")
                logged = time.monotonic()
        log.info(f"Success! Details of {done} photos read")

    @staticmethod
    def _store_details(
        index: PhotoIndex, chunk: list[tuple[int, Photo]], magick: ImageMagick
    ) -> None:
        index.set_details(
            replace(photo, details=read_details(photo.id, magick))
            for _, photo in chunk
            if os.path.isfile(photo.id)
        )


def _replace_photos(index: PhotoIndex, plugin: Plugin) -> None:
    """The whole listing of a plugin with ``source_photos``."""
    photos = list(plugin.source_photos())
    if not photos and index.has_photos(plugin.source):
        raise SourceUnavailable(
            f"listed no photos: its {index.count_source(plugin.source)} photos"
            " are kept in the index"
        )
    index.replace_source(plugin.source, photos)
    log.info("Success!")


def _plugin_failed(plugin: Plugin, problem: str) -> None:
    log.error(problem)
    ProblemStore().report(plugin, problem, by_core=True)


def _index_plugin(index: PhotoIndex, plugin: Plugin) -> str | None:
    """The whole listing of a plugin source; its problem, if it failed."""
    log.info(f"Full listing of plugin '{plugin.name}' source...")

    def progress(listed: int) -> None:
        log.info(f"Plugin '{plugin.name}' source: {listed} photos listed")

    try:
        result = PluginSource(plugin).sync(index, progress=progress)
    except Exception as error:
        problem = f"Error listing plugin '{plugin.name}' source: {error!r}"
        _plugin_failed(plugin, problem)
        return problem
    ProblemStore().succeeded(plugin, by_core=True)
    log.info(f"Success! {result.photos} photos")
    return None


def run_indexing(config: ValueSource, plugins: PluginManager) -> None:
    """``epiframe index``: do the due full scans unless another process does."""
    with try_lock(index_lock_file(config)) as free:
        if not free:
            log.info("Another process is updating the photo index")
            return
        sources = Sources(config, plugins, cache(lambda: drive_source(config)))
        with PhotoIndex(config.get("photo_db_file")) as index:
            sources.index(index)


# progress of the background indexing, read without PhotoIndex (which writes the
# schema when it opens the database): a running local full scan, a Drive listing,
# the listings of the plugins
PROGRESS_QUERY = (
    "SELECT"
    " (SELECT count(*) FROM source_state WHERE source = :local AND key = :pass),"
    " (SELECT count(*) FROM source_state WHERE source = :local AND key LIKE :seen),"
    " (SELECT count(*) FROM source_state WHERE source = :local AND key LIKE :folder"
    # an estimate only after a full scan with the settings of the running one
    "  AND EXISTS (SELECT 1 FROM source_state AS done JOIN source_state AS pass"
    "   ON pass.source = done.source AND pass.key = :pass AND pass.value = done.value"
    "   WHERE done.source = :local AND done.key = :settings)),"
    " (SELECT count(*) FROM listing WHERE source = :drive),"
    " (SELECT count(*) FROM listing WHERE source LIKE :plugins)"
)
Progress = tuple[int, int, int, int, int]


def indexing_text(database: str) -> str:
    """What the background indexing does now (``""``: nothing), e.g. ``Local:
    120 of about 3000 folders``. Read-only: the status bar asks every 10 s."""
    progress = _read_progress(database)
    return _progress_text(*progress) if progress else ""


def _read_progress(database: str) -> Progress | None:
    """A running local full scan, its seen and known folders, the photos of a
    Drive listing and of the plugins' listings; ``None`` without a (readable)
    index."""
    if not Path(database).is_file():
        return None
    try:
        uri = f"{Path(database).absolute().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as connection:
            row: Progress = connection.execute(
                PROGRESS_QUERY,
                {
                    "local": LOCAL_SOURCE,
                    "pass": PASS_KEY,
                    "settings": SETTINGS_KEY,
                    "seen": SEEN_KEY + "%",
                    "folder": FOLDER_KEY + "%",
                    "drive": DRIVE_SOURCE,
                    "plugins": PLUGIN_PREFIX + "%",
                },
            ).fetchone()
    except sqlite3.Error:  # e.g. an index of an older version, being written
        return None
    return row


def _progress_text(
    running: int, seen: int, folders: int, listed: int, plugins: int
) -> str:
    parts = [_local_text(seen, folders)] if running else []
    listings = (("Drive", listed), ("Plugins", plugins))
    parts += [f"{name}: {count} photos listed" for name, count in listings if count]
    return ", ".join(parts)


def _local_text(seen: int, folders: int) -> str:
    estimate = f" of about {folders}" if folders and folders >= seen else ""
    return f"Local: {seen}{estimate} folders"


def _local_progress(done: int, total: int | None) -> None:
    """Log the progress of a full scan (also what the service's watchdog of the
    background indexing waits for)."""
    estimate = f" of about {total}" if total and total >= done else ""
    log.info(f"Local source: {done}{estimate} folders scanned")


def _drive_progress(listed: int) -> None:
    log.info(f"Google Drive source: {listed} photos listed")
