"""Installs, updates and removes the plugins of the catalog
(:mod:`epiframe.plugins.catalog`) in the plugins folder.

A plugin is the ZIP archive of the default branch of its GitHub repository
(no git on the frame). It is checked before it replaces anything: one top
folder, no paths out of it, no links, limited sizes, ``_plugin.py`` and its
``requires`` (read, not run). The new folder is prepared in ``.installer`` of the
plugins folder (the same file system: the swap is a rename) and the old one goes
only after the new one is in place.

An update keeps ``config.cfg`` and the data files of the plugin: the files and
folders of the old folder the new version doesn't have, except Python code (a
cache, a login token). A folder with ``.git`` is left to git. The Python packages
of ``requirements.txt`` are installed by the installer of ePiframe (root): the
WebUI shows its command. The running service loads the change after a restart.
"""

import ast
import json
import shutil
import stat
import zipfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

import requests

from epiframe.core.files import try_lock, write_text_atomic
from epiframe.core.logs import get_logger
from epiframe.core.releases import deb_installed
from epiframe.plugins.catalog import Entry
from epiframe.plugins.manager import PLUGIN_FILE, needs_newer
from epiframe.plugins.network import new_session
from epiframe.version import __version__

ARCHIVE_URL = "https://api.github.com/repos/{owner}/{repo}/zipball"
API_HEADERS = {"Accept": "application/vnd.github+json"}
LARGEST_ARCHIVE = 20 * 1024 * 1024  # bytes downloaded
LARGEST_CONTENT = 100 * 1024 * 1024  # bytes extracted
DOWNLOAD_TIMEOUT = 60  # seconds without an answer
CHUNK = 64 * 1024
WORK_FOLDER = ".installer"  # in the plugins folder (not a plugin: no _plugin.py)
LOCK_FILE = "lock"
MARKER = ".epiframe_install.json"  # where the plugin came from
CONFIG = "config.cfg"
REQUIREMENTS = "requirements.txt"
GIT = ".git"
CODE = (".py", ".pyc")
DEB_PACKAGES = "sudo dpkg-reconfigure epiframe"
PACKAGES = "sudo ./install.sh --plugins (in the ePiframe folder)"
NOT_KEPT = ("__pycache__", MARKER)

log = get_logger("plugins.installer")


class InstallError(Exception):
    """The plugin wasn't installed, updated or removed (the message says why)."""


def packages_command() -> str:
    """The command that installs the Python packages of the plugins."""
    return DEB_PACKAGES if deb_installed() else PACKAGES


@dataclass(frozen=True)
class Installed:
    """A plugin folder: where the installer got it from (``url`` and ``commit``,
    empty when it was copied by hand) and whether git keeps it."""

    folder: Path
    url: str = ""
    commit: str = ""
    installed: datetime | None = None
    git: bool = False


def _marker(folder: Path) -> dict[str, Any]:
    try:
        content = json.loads((folder / MARKER).read_text(encoding="utf-8"))
        return {
            "url": str(content["url"]),
            "commit": str(content["commit"]),
            "installed": datetime.fromisoformat(content["installed"]),
        }
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def installed_plugin(directory: Path, name: str) -> Installed | None:
    """The plugin folder ``name`` of ``directory``, ``None``: there is none."""
    folder = directory / name
    if not (folder / PLUGIN_FILE).is_file():
        return None
    return Installed(folder, git=(folder / GIT).exists(), **_marker(folder))


@dataclass(frozen=True)
class Result:
    folder: Path
    commit: str
    updated: bool  # there was a folder before
    requirements: bool  # it has Python packages to install


# --------------------------------------------------------------------- download


def download(session: requests.Session, url: str, path: Path) -> None:
    """``url`` into ``path`` (at most :data:`LARGEST_ARCHIVE` bytes)."""
    try:
        with session.get(
            url, stream=True, timeout=DOWNLOAD_TIMEOUT, headers=API_HEADERS
        ) as response:
            if not response.ok:
                raise InstallError(f"GitHub answered {response.status_code} ({url})")
            _write(response.iter_content(CHUNK), path)
    except requests.RequestException as error:
        raise InstallError(f"No connection to GitHub: {error}") from error


def _write(chunks: Iterable[bytes], path: Path) -> None:
    size = 0
    with path.open("wb") as file:
        for chunk in chunks:
            size += len(chunk)
            if size > LARGEST_ARCHIVE:
                raise InstallError(
                    f"The archive is bigger than {LARGEST_ARCHIVE // 2**20} MB"
                )
            file.write(chunk)


# ---------------------------------------------------------------------- extract


def extract(archive: Path, target: Path) -> str:
    """The files of the one top folder of ``archive`` into ``target``; returns
    the commit (GitHub names the folder ``<owner>-<repo>-<commit>``)."""
    try:
        with zipfile.ZipFile(archive) as zip_file:
            members = zip_file.infolist()
            top = _top(members)
            _check_size(members)
            target.mkdir(parents=True)
            for member in members:
                _extract(zip_file, member, target)
    except zipfile.BadZipFile as error:
        raise InstallError(f"Not a ZIP archive: {error}") from error
    return top.rpartition("-")[2]


def _top(members: list[zipfile.ZipInfo]) -> str:
    tops = {PurePosixPath(member.filename).parts[0] for member in members}
    if len(tops) != 1:
        raise InstallError("The archive must have one top folder")
    return tops.pop()


def _check_size(members: list[zipfile.ZipInfo]) -> None:
    if sum(member.file_size for member in members) > LARGEST_CONTENT:
        raise InstallError(
            f"The plugin is bigger than {LARGEST_CONTENT // 2**20} MB unpacked"
        )


def _inner(member: zipfile.ZipInfo) -> tuple[str, ...]:
    """The path of ``member`` inside the top folder (refuses paths out of it)."""
    path = PurePosixPath(member.filename)
    parts = path.parts[1:]
    if path.is_absolute() or ".." in parts or "\\" in member.filename:
        raise InstallError(f"A path out of the plugin folder: {member.filename!r}")
    return parts


def _is_link(member: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(member.external_attr >> 16)


def _extract(zip_file: zipfile.ZipFile, member: zipfile.ZipInfo, target: Path) -> None:
    parts = _inner(member)
    if not parts or _is_link(member):  # the top folder; links are left out
        return
    destination = target.joinpath(*parts)
    if member.is_dir():
        destination.mkdir(parents=True, exist_ok=True)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zip_file.open(member) as source, destination.open("wb") as file:
        shutil.copyfileobj(source, file)


# ----------------------------------------------------------------------- checks


def source_requires(source: str) -> str:
    """``requires`` of the class ``Plugin`` in the code of ``_plugin.py`` (not
    run); empty: none found."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ""
    values = [_requires(statement) for statement in _plugin_class(tree)]
    return next((value for value in values if value), "")


def _plugin_class(tree: ast.Module) -> list[ast.stmt]:
    """The statements of the class ``Plugin`` (empty: no such class)."""
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "Plugin":
            return node.body
    return []


def _assigned(statement: ast.stmt) -> tuple[ast.expr, ast.expr] | None:
    """The target and the value of ``name = value`` / ``name: type = value``."""
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        return statement.targets[0], statement.value
    if isinstance(statement, ast.AnnAssign) and statement.value is not None:
        return statement.target, statement.value
    return None


def _requires(statement: ast.stmt) -> str:
    target, value = _assigned(statement) or (None, None)
    if not (isinstance(target, ast.Name) and target.id == "requires"):
        return ""
    return _text(value)


def _text(value: ast.expr | None) -> str:
    """The value of a string constant (empty: something else)."""
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return value.value
    return ""


def check_plugin(folder: Path, version: str) -> None:
    """Refuses a folder without ``_plugin.py`` or one for a newer ePiframe."""
    plugin_file = folder / PLUGIN_FILE
    if not plugin_file.is_file():
        raise InstallError(f"Not an ePiframe plugin: no {PLUGIN_FILE}")
    requires = source_requires(plugin_file.read_text(encoding="utf-8"))
    reason = needs_newer(requires, version)
    if reason:
        raise InstallError(f"The plugin can't run here: {reason}")


# ------------------------------------------------------------------------ swap


def _kept(item: Path, new: Path) -> bool:
    """Whether the update keeps ``item`` of the old folder."""
    if item.name == CONFIG:
        return True
    added = (new / item.name).exists() or item.name in NOT_KEPT
    return not added and item.suffix not in CODE


def keep_data(old: Path, new: Path) -> None:
    """``config.cfg`` and the data files of the old folder into the new one
    (copies: the old folder stays whole until the swap)."""
    for item in old.iterdir():
        if not _kept(item, new):
            continue
        if item.is_dir():
            shutil.copytree(item, new / item.name, symlinks=True)
        else:
            shutil.copy2(item, new / item.name)


def swap(target: Path, new: Path, old_place: Path) -> None:
    """``new`` as ``target``; the old ``target`` back when that fails."""
    had_old = target.exists()
    if had_old:
        target.rename(old_place)
    try:
        new.rename(target)
    except OSError:
        if had_old:
            old_place.rename(target)
        raise
    if had_old:
        shutil.rmtree(old_place, ignore_errors=True)


def _write_marker(folder: Path, url: str, commit: str) -> None:
    content = {
        "url": url,
        "commit": commit,
        "installed": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    write_text_atomic(folder / MARKER, json.dumps(content))


# -------------------------------------------------------------------- installer


class Installer:
    """Installs into the plugins folder ``directory`` for ePiframe ``version``."""

    def __init__(
        self,
        directory: Path | str,
        session: requests.Session | None = None,
        version: str = __version__,
    ) -> None:
        self.directory = Path(directory)
        self.session = session or new_session()
        self.version = version

    @property
    def work(self) -> Path:
        return self.directory / WORK_FOLDER

    @contextmanager
    def _locked(self) -> Iterator[Path]:
        """The empty work folder, held by this installation only."""
        self.work.mkdir(parents=True, exist_ok=True)
        with try_lock(self.work / LOCK_FILE) as held:
            if not held:
                raise InstallError("Another plugin installation is running")
            self._clean()
            try:
                yield self.work
            finally:
                self._clean()

    def _clean(self) -> None:
        for item in self.work.iterdir():
            if item.name == LOCK_FILE:
                continue
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)

    def _folder(self, name: str) -> Path:
        folder = self.directory / name
        if (folder / GIT).exists():
            raise InstallError(
                f"{folder} is a git checkout: update it with git (git pull)"
            )
        return folder

    def install(self, entry: Entry) -> Result:
        """Installs or updates the plugin of ``entry``."""
        reason = entry.unsupported(self.version)
        if reason:
            raise InstallError(f"{entry.name}: {reason}")
        target = self._folder(entry.name)
        try:
            with self._locked() as work:
                result = self._install(entry, target, work)
        except OSError as error:
            raise InstallError(
                f"The plugin folder can't be changed: {error}"
            ) from error
        log.info(f"Plugin {entry.name} installed from {entry.url} ({result.commit})")
        return result

    def _install(self, entry: Entry, target: Path, work: Path) -> Result:
        archive = work / "plugin.zip"
        download(
            self.session,
            ARCHIVE_URL.format(owner=entry.owner, repo=entry.repo),
            archive,
        )
        new = work / "new"
        commit = extract(archive, new)
        check_plugin(new, self.version)
        updated = target.exists()
        if updated:
            keep_data(target, new)
        _write_marker(new, entry.url, commit)
        swap(target, new, work / "old")
        return Result(target, commit, updated, (target / REQUIREMENTS).is_file())

    def remove(self, name: str) -> None:
        """Deletes the plugin folder ``name`` (with its settings and data)."""
        target = self._folder(name)
        if not target.is_dir():
            raise InstallError(f"No plugin folder {name!r}")
        try:
            with self._locked() as work:
                target.rename(work / "removed")
        except OSError as error:
            raise InstallError(
                f"The plugin folder can't be removed: {error}"
            ) from error
        log.info(f"Plugin {name} removed")
