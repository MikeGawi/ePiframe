"""The backup archive: a ZIP file with these files only (others are ignored).

``backup.json``: the format, the ePiframe version, the time and the plugins (their
folders and the repositories they were installed from); ``config.cfg``;
``plugins/order.cfg`` and ``plugins/tiles.cfg``; ``plugins/<folder>/config.cfg``
and ``plugins/cadence_<folder>.cfg``.
With the logins also ``users.db``, ``drive_key.json`` and
``plugins/<folder>/oauth_token.json``. The plugins' code isn't in it.

A file from outside is never unpacked: the known names are read into memory, with
a size limit, and the folder names must be Python identifiers (as of plugins).
"""

import io
import json
import zipfile
from dataclasses import dataclass
from typing import Any

from epiframe.backup import BackupError
from epiframe.backup.crypto import decrypt, encrypt
from epiframe.plugins.cadence import cadence_name
from epiframe.plugins.installer import CONFIG
from epiframe.plugins.manager import ORDER_FILE
from epiframe.plugins.oauth import TOKEN_FILE
from epiframe.tiles.layout import LAYOUT_FILE

FORMAT = 1  # raised when an older ePiframe couldn't restore the archive right
LARGEST = 10 * 1024 * 1024  # bytes: of the file, and of all its unpacked files
MANIFEST = "backup.json"
CONFIG_FILE = "config.cfg"
USERS_FILE = "users.db"
DRIVE_KEY_FILE = "drive_key.json"
PLUGINS = "plugins"


@dataclass(frozen=True)
class PluginBackup:
    """A plugin folder; ``url``: the repository the installer got it from (empty:
    copied by hand), ``token``: its login to a service, ``cadence``: the cadence
    of its photo source (in the plugins folder)."""

    folder: str
    url: str = ""
    config: str | None = None
    token: str | None = None
    cadence: str | None = None


@dataclass(frozen=True)
class Backup:
    version: str  # of ePiframe
    created: str  # ISO 8601
    config: str
    order: str = ""
    tiles: str = ""
    plugins: tuple[PluginBackup, ...] = ()
    users: bytes | None = None
    drive_key: str | None = None

    @property
    def logins(self) -> bool:
        tokens = any(plugin.token is not None for plugin in self.plugins)
        return tokens or self.users is not None or self.drive_key is not None


# ------------------------------------------------------------------------ write


def _manifest(backup: Backup) -> str:
    content = {
        "format": FORMAT,
        "version": backup.version,
        "created": backup.created,
        "plugins": [
            {"folder": plugin.folder, "url": plugin.url} for plugin in backup.plugins
        ],
    }
    return json.dumps(content, indent=2) + "\n"


def files(backup: Backup) -> dict[str, str | bytes | None]:
    """The files of the archive of ``backup`` by their names (``None``: not in it)."""
    files: dict[str, str | bytes | None] = {
        MANIFEST: _manifest(backup),
        CONFIG_FILE: backup.config,
        f"{PLUGINS}/{ORDER_FILE}": backup.order,
        f"{PLUGINS}/{LAYOUT_FILE}": backup.tiles,
        USERS_FILE: backup.users,
        DRIVE_KEY_FILE: backup.drive_key,
    }
    for plugin in backup.plugins:
        files[f"{PLUGINS}/{plugin.folder}/{CONFIG}"] = plugin.config
        files[f"{PLUGINS}/{plugin.folder}/{TOKEN_FILE}"] = plugin.token
        files[f"{PLUGINS}/{cadence_name(plugin.folder)}"] = plugin.cadence
    return files


def pack(backup: Backup, password: str = "") -> bytes:
    """The archive of ``backup``, encrypted with ``password`` if there is one."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files(backup).items():
            if content is not None:
                archive.writestr(name, content)
    data = buffer.getvalue()
    return encrypt(data, password) if password else data


# ------------------------------------------------------------------------- read


class _Reader:
    """The files of an archive, at most :data:`LARGEST` bytes of them."""

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self._archive = archive
        self._names = set(archive.namelist())
        self._left = LARGEST

    def data(self, name: str) -> bytes | None:
        if name not in self._names:
            return None
        with self._archive.open(name) as file:
            content = file.read(self._left + 1)
        self._left -= len(content)
        if self._left < 0:
            raise BackupError("The backup is too big")
        return content

    def text(self, name: str) -> str | None:
        content = self.data(name)
        return None if content is None else content.decode()


def _plugin(reader: _Reader, item: dict[str, Any]) -> PluginBackup:
    folder = str(item["folder"])
    if not folder.isidentifier():
        raise BackupError(f"A wrong name of a plugin folder: {folder!r}")
    return PluginBackup(
        folder,
        str(item["url"]),
        reader.text(f"{PLUGINS}/{folder}/{CONFIG}"),
        reader.text(f"{PLUGINS}/{folder}/{TOKEN_FILE}"),
        reader.text(f"{PLUGINS}/{cadence_name(folder)}"),
    )


def _read_manifest(reader: _Reader) -> dict[str, Any]:
    manifest = json.loads(reader.text(MANIFEST) or "{}")
    if not isinstance(manifest, dict) or "format" not in manifest:
        raise BackupError("This is not a backup of ePiframe")
    if int(manifest["format"]) > FORMAT:
        raise BackupError(
            "The backup was made by a newer ePiframe"
            f" ({manifest.get('version')}): update this one first"
        )
    return manifest


def _read(reader: _Reader) -> Backup:
    manifest = _read_manifest(reader)
    config = reader.text(CONFIG_FILE)
    if config is None:
        raise BackupError(f"The backup has no {CONFIG_FILE}")
    return Backup(
        version=str(manifest["version"]),
        created=str(manifest["created"]),
        config=config,
        order=reader.text(f"{PLUGINS}/{ORDER_FILE}") or "",
        tiles=reader.text(f"{PLUGINS}/{LAYOUT_FILE}") or "",
        plugins=tuple(_plugin(reader, item) for item in manifest["plugins"]),
        users=reader.data(USERS_FILE),
        drive_key=reader.text(DRIVE_KEY_FILE),
    )


def unpack(data: bytes, password: str = "") -> Backup:
    """The backup in ``data`` (a file from outside: checked)."""
    if len(data) > LARGEST:
        raise BackupError("The backup is too big")
    try:
        with zipfile.ZipFile(io.BytesIO(decrypt(data, password))) as archive:
            return _read(_Reader(archive))
    except zipfile.BadZipFile:
        raise BackupError("This is not a backup of ePiframe") from None
    except (
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        NotImplementedError,
    ) as error:
        raise BackupError(f"The backup is damaged: {error!r}") from error
