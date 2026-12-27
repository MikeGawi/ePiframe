"""Makes a backup of the frame (:mod:`epiframe.backup.archive`)."""

import os
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from epiframe.backup import BackupError
from epiframe.backup.archive import Backup, PluginBackup, pack
from epiframe.config.base import ConfigBase
from epiframe.core.files import write_bytes_atomic
from epiframe.plugins.cadence import cadence_name
from epiframe.plugins.installer import CONFIG, installed_plugin
from epiframe.plugins.manager import ORDER_FILE, PLUGIN_FILE
from epiframe.plugins.oauth import TOKEN_FILE
from epiframe.tiles.layout import LAYOUT_FILE
from epiframe.version import __version__

PRIVATE = 0o600
ENCRYPTED = ".encrypted"  # added to the file name


def _text(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.is_file() else None


def _is_plugin(folder: Path) -> bool:
    """A plugin, or the settings of one that isn't installed (yet)."""
    files = (folder / PLUGIN_FILE, folder / CONFIG)
    return folder.name.isidentifier() and any(file.is_file() for file in files)


def _plugin(folder: Path, logins: bool) -> PluginBackup:
    installed = installed_plugin(folder.parent, folder.name)
    return PluginBackup(
        folder.name,
        installed.url if installed else "",
        _text(folder / CONFIG),
        _text(folder / TOKEN_FILE) if logins else None,
        _text(folder.parent / cadence_name(folder.name)),
    )


def _plugins(directory: Path, logins: bool) -> tuple[PluginBackup, ...]:
    if not directory.is_dir():
        return ()
    folders = sorted(item for item in directory.iterdir() if _is_plugin(item))
    return tuple(_plugin(folder, logins) for folder in folders)


def _database(path: Path) -> bytes | None:
    """The content of the SQLite file (whole, also while it is written to)."""
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path)) as db:
        return db.serialize()


def _logins(config: ConfigBase, users: Path) -> tuple[bytes | None, str | None]:
    return _database(users), _text(Path(config.get("drive_key_file")))


def collect(
    config: ConfigBase, plugins: Path, users: Path, logins: bool = False
) -> Backup:
    """The backup of the frame: the saved settings of ``config``, the folder
    ``plugins``; with ``logins`` also ``users`` (``users.db``), the Google Drive
    key and the logins of the plugins."""
    try:
        database, key = _logins(config, users) if logins else (None, None)
        return Backup(
            version=__version__,
            created=datetime.now().astimezone().isoformat(timespec="seconds"),
            config=config.path.read_text(encoding="utf-8"),
            order=_text(plugins / ORDER_FILE) or "",
            tiles=_text(plugins / LAYOUT_FILE) or "",
            plugins=_plugins(plugins, logins),
            users=database,
            drive_key=key,
        )
    except (OSError, ValueError, sqlite3.Error) as error:
        raise BackupError(f"A file of the frame can't be read: {error}") from error


def file_name(password: str = "", now: float | None = None) -> str:
    moment = datetime.fromtimestamp(time.time() if now is None else now)
    name = f"epiframe-backup-{moment:%Y%m%d-%H%M%S}.zip"
    return name + ENCRYPTED if password else name


def _write(data: bytes, target: Path) -> Path:
    write_bytes_atomic(target, data)
    os.chmod(target, PRIVATE)
    return target


def save(backup: Backup, target: Path, password: str = "") -> Path:
    """Write the archive, readable only by its owner, to ``target``; to the
    temporary folder when the user of the frame can't write there (the DEB
    package's user in another user's folder). Return where it is."""
    data = pack(backup, password)
    try:
        return _write(data, target)
    except PermissionError:
        return _write(data, Path(tempfile.gettempdir(), target.name))
    except OSError as error:
        raise BackupError(f"The backup can't be saved: {error}") from error
