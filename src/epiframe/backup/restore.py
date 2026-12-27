"""Restores a backup in two steps: :func:`check` changes nothing and says what
would happen, :func:`restore` does it.

Settings that don't fit this frame (a folder or a program that isn't here, a
missing Google Drive key) get their default value, or the source they belong to
is turned off: the plan names them. What the frame has now is saved first in
``paths.BEFORE_RESTORE_FILE``. The plugins that aren't here are installed from the
catalog (only from there: a backup can't bring code); the settings of the others
wait in their folder. Plugins the backup doesn't have stay as they are.
"""

import os
import re
import sqlite3
import tempfile
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from epiframe.backup import BackupError
from epiframe.backup.archive import Backup, PluginBackup
from epiframe.backup.make import PRIVATE, collect, save
from epiframe.config import paths
from epiframe.config.base import ConfigBase
from epiframe.config.manager import ConfigManager
from epiframe.config.property import ConfigError, ConfigProperty, ConfigWarning
from epiframe.core.files import write_bytes_atomic, write_text_atomic
from epiframe.core.first_setup import FirstSetup
from epiframe.core.logs import get_logger
from epiframe.plugins.cadence import cadence_name
from epiframe.plugins.catalog import Catalog, Entry, read_catalog
from epiframe.plugins.installer import CONFIG, Installer, InstallError
from epiframe.plugins.manager import ORDER_FILE, PLUGIN_FILE, needs_newer
from epiframe.plugins.oauth import TOKEN_FILE
from epiframe.sources.drive_setup import KeyFileError, ServiceAccountKey, save_key
from epiframe.tiles.layout import LAYOUT_FILE
from epiframe.users.store import Users
from epiframe.version import __version__, display_version

KEY_ENTRY = "drive_key_file"
PHOTOS_ENTRY = "local_path"  # its folder is created when the file is loaded

log = get_logger("backup")


@dataclass(frozen=True)
class Target:
    """The frame: its settings, plugins folder and ``users.db``."""

    config: ConfigBase
    plugins: Path
    users: Path

    @property
    def key_file(self) -> str:
        """Where the Google Drive key of this frame is, or goes."""
        return self.config.get(KEY_ENTRY) or str(self.config.get_default(KEY_ENTRY))

    def has_plugin(self, folder: str) -> bool:
        return (self.plugins / folder / PLUGIN_FILE).is_file()


@dataclass(frozen=True)
class Plan:
    """What restoring ``backup`` does; ``config``: the settings for this frame,
    ``users``: the names of the users in it, ``notes``: what to know before."""

    backup: Backup
    config: str
    present: tuple[str, ...]  # the plugins that are here
    missing: tuple[str, ...]
    users: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def logins(self) -> list[str]:
        """The folders of the plugins with a login in the backup."""
        plugins = self.backup.plugins
        return [plugin.folder for plugin in plugins if plugin.token is not None]


@dataclass
class Outcome:
    saved: Path  # the backup of what was there before
    changed: list[str] = field(default_factory=list)  # plugin folders
    installed: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)  # folder -> why
    packages: list[str] = field(default_factory=list)  # need Python packages


# --------------------------------------------------------------------- settings


def _problem(config: ConfigBase, entry: ConfigProperty) -> str:
    try:
        entry.validate(config)
    except ConfigWarning:
        return ""
    except ConfigError as error:
        return str(error)
    return ""


def _default(config: ConfigBase, entry: ConfigProperty) -> None:
    config.set(entry.name, entry.normalized(str(config.get_default(entry.name))))


def _fit_entry(config: ConfigBase, entry: ConfigProperty) -> str:
    """Make a wrong entry right; what was done (empty: it was right)."""
    problem = _problem(config, entry)
    if not problem:
        return ""
    _default(config, entry)
    if not _problem(config, entry):
        return f"{entry.name} gets its default value: {problem}"
    if entry.dependency is None or entry.dependency_value is not None:
        raise BackupError(f"The settings can't be used here: {problem}")
    config.set(entry.dependency, "0")
    return f"{entry.dependency} is turned off: {problem}"


def _load(path: Path) -> tuple[ConfigManager, list[str]]:
    try:
        return ConfigManager(path, paths.CONFIG_FILE_DEFAULT), []
    except OSError as error:
        # the photo folder can't be created here: without it
        text = path.read_text(encoding="utf-8")
        kept = re.sub(rf"(?m)^{PHOTOS_ENTRY}\s*[=:].*\n?", "", text)
        path.write_text(kept, encoding="utf-8")
        note = f"{PHOTOS_ENTRY} gets its default value: {error}"
        return ConfigManager(path, paths.CONFIG_FILE_DEFAULT), [note]


def _key_entry(config: ConfigBase, backup: Backup, key_file: str, here: Path) -> str:
    """The value of the Google Drive key entry while the settings are checked:
    a file that is ``here`` for the key of the backup, which is saved later."""
    if backup.drive_key is not None:
        return str(here)
    own = config.get(KEY_ENTRY)
    return own if Path(own).is_file() else key_file


def _obsolete_notes(config: ConfigBase) -> list[str]:
    names = ", ".join(config.get_obsolete())
    return [f"Settings this version doesn't have are left out: {names}"] * bool(names)


def _fit(backup: Backup, key_file: str) -> tuple[str, list[str]]:
    """The settings of ``backup`` for this frame and what had to be changed."""
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder, "config.cfg")
        file.write_text(backup.config, encoding="utf-8")
        config, notes = _load(file)
        config.set(KEY_ENTRY, _key_entry(config, backup, key_file, file))
        notes += filter(None, [_fit_entry(config, entry) for entry in config.settings])
        if backup.drive_key is not None:
            config.set(KEY_ENTRY, key_file)
        return config.render(), notes + _obsolete_notes(config)


# ------------------------------------------------------------------------ check


def _user_names(data: bytes | None) -> tuple[str, ...]:
    """The users of the ``users.db`` in ``data`` (checked that it is one)."""
    if data is None:
        return ()
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(data)
            rows = db.execute("SELECT username FROM users ORDER BY id").fetchall()
    except (sqlite3.Error, MemoryError) as error:  # (an empty file)
        raise BackupError(f"The users in the backup can't be read: {error}") from error
    return tuple(str(name) for (name,) in rows)


def _check_key(key: str | None) -> None:
    try:
        if key is not None:
            ServiceAccountKey.parse(key)
    except KeyFileError as error:
        raise BackupError(f"The Google Drive key in the backup: {error}") from error


def _version_notes(backup: Backup) -> list[str]:
    if not needs_newer(backup.version, __version__):
        return []
    made = display_version(backup.version)
    return [f"The backup was made by a newer ePiframe ({made}): better update first"]


def _settings(backup: Backup, key_file: str) -> tuple[str, list[str]]:
    try:
        return _fit(backup, key_file)
    except BackupError:
        raise
    except Exception as error:  # any problem of a file from outside
        raise BackupError(f"The settings can't be read: {error}") from error


def check(backup: Backup, target: Target) -> Plan:
    """What restoring ``backup`` would do; raises :class:`BackupError` when it
    can't be restored. Nothing is changed."""
    _check_key(backup.drive_key)
    users = _user_names(backup.users)
    config, notes = _settings(backup, target.key_file)
    folders = [plugin.folder for plugin in backup.plugins]
    present = tuple(filter(target.has_plugin, folders))
    missing = tuple(name for name in folders if name not in present)
    notes = [*_version_notes(backup), *notes]
    return Plan(backup, config, present, missing, users, tuple(notes))


def summary(plan: Plan) -> list[str]:
    """What restoring does, for the WebUI and the console."""
    parts = (
        ("The settings of the frame are replaced (config.cfg)", True),
        (f"Plugins that get their settings: {', '.join(plan.present)}", plan.present),
        (
            "Plugins to install from the catalog, with their settings:"
            f" {', '.join(plan.missing)}",
            plan.missing,
        ),
        ("The order of the plugins and the tiles are replaced", True),
        (f"The WebUI users are replaced with: {', '.join(plan.users)}", plan.users),
        ("The WebUI users are removed: no login", _no_users(plan)),
        ("The Google Drive key is replaced", plan.backup.drive_key is not None),
        (f"Logins of plugins: {', '.join(plan.logins)}", plan.logins),
    )
    return [text for text, wanted in parts if wanted]


def _no_users(plan: Plan) -> bool:
    return plan.backup.users is not None and not plan.users


# ---------------------------------------------------------------------- restore


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_bytes_atomic(path, data)
    os.chmod(path, PRIVATE)


def _write_plugin(plugin: PluginBackup, directory: Path) -> None:
    folder = directory / plugin.folder
    folder.mkdir(parents=True, exist_ok=True)
    if plugin.config is not None:
        write_text_atomic(folder / CONFIG, plugin.config)
    if plugin.token is not None:
        _write_private(folder / TOKEN_FILE, plugin.token.encode())
    if plugin.cadence is not None:
        write_text_atomic(directory / cadence_name(plugin.folder), plugin.cadence)


def _write(plan: Plan, target: Target) -> None:
    """The files; ``config.cfg`` last: the service loads it at once."""
    backup = plan.backup
    if backup.drive_key is not None:
        save_key(backup.drive_key, target.key_file)
    if backup.users is not None:
        _write_private(target.users, backup.users)
        Users(target.users)  # adds what a file of an older version misses
    target.plugins.mkdir(parents=True, exist_ok=True)
    for plugin in backup.plugins:
        _write_plugin(plugin, target.plugins)
    write_text_atomic(target.plugins / ORDER_FILE, backup.order)
    write_text_atomic(target.plugins / LAYOUT_FILE, backup.tiles)
    write_text_atomic(target.config.path, plan.config)


def _entry(plugin: PluginBackup, catalog: Catalog) -> Entry:
    """The catalog entry of ``plugin`` (of the same repository, when known)."""
    entry = catalog.find(plugin.folder)
    if entry is None or plugin.url not in ("", entry.url):
        raise InstallError(
            catalog.error or "it is not in the catalog: copy its folder by hand"
        )
    return entry


def _install(
    plugin: PluginBackup, catalog: Catalog, installer: Installer, outcome: Outcome
) -> None:
    try:
        result = installer.install(_entry(plugin, catalog))
    except InstallError as error:
        outcome.failed[plugin.folder] = str(error)
        return
    outcome.installed.append(plugin.folder)
    if result.requirements:
        outcome.packages.append(plugin.folder)


def _install_missing(
    plan: Plan, target: Target, outcome: Outcome, read: Callable[[], Catalog]
) -> None:
    missing = [item for item in plan.backup.plugins if item.folder in plan.missing]
    if not missing:
        return
    catalog, installer = read(), Installer(target.plugins)
    for plugin in missing:
        _install(plugin, catalog, installer, outcome)
    # loading the plugins meanwhile would have dropped those not here yet
    write_text_atomic(target.plugins / ORDER_FILE, plan.backup.order)


def restore(
    plan: Plan, target: Target, read: Callable[[], Catalog] = read_catalog
) -> Outcome:
    """Do what ``plan`` says; the plugins are loaded after a restart."""
    now = collect(target.config, target.plugins, target.users, logins=True)
    before = Path(paths.BEFORE_RESTORE_FILE)
    before.parent.mkdir(parents=True, exist_ok=True)
    outcome = Outcome(save(now, before), changed=list(plan.present))
    try:
        _write(plan, target)
        _install_missing(plan, target, outcome, read)
    except OSError as error:
        raise BackupError(
            f"Restored only in part: {error}. What was there before is in"
            f" {outcome.saved}: restore it when the problem is solved"
        ) from error
    FirstSetup().finish()  # a frame with a restored backup is set up
    log.info(f"Backup of {plan.backup.created} restored, the state before: {before}")
    return outcome
