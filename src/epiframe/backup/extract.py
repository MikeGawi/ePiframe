"""``epiframe restore FILE --extract FOLDER``: the files of a backup, e.g. of an
encrypted one (that no ZIP tool opens), to look into, without restoring.

Only the files a backup has are written (:func:`archive.files`), by their own
names, so nothing of the archive chooses a path. They hold the settings with the
tokens, and maybe the logins: the folder is new, only for its owner (``0700``,
the files ``0600``), and an existing folder that isn't empty is refused.
"""

import os
from pathlib import Path

from epiframe.backup import BackupError
from epiframe.backup.archive import Backup, files

PRIVATE_FOLDER = 0o700
PRIVATE_FILE = 0o600


def extract(backup: Backup, folder: Path) -> list[str]:
    """Write the files of ``backup`` into ``folder``; their names."""
    _make_folder(folder)
    written = []
    for name, content in files(backup).items():
        if content:  # nothing for a file the backup hasn't got
            _write(folder, name, content)
            written.append(name)
    return written


def _make_folder(folder: Path) -> None:
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise BackupError(
            f"{folder} exists and isn't an empty folder: choose a new one"
        )
    try:
        folder.mkdir(mode=PRIVATE_FOLDER, parents=True, exist_ok=True)
        folder.chmod(PRIVATE_FOLDER)
    except OSError as error:
        raise BackupError(f"Can't make the folder {folder}: {error}") from error


def _write(folder: Path, name: str, content: str | bytes) -> None:
    path = folder / name
    data = content.encode() if isinstance(content, str) else content
    try:
        path.parent.mkdir(mode=PRIVATE_FOLDER, parents=True, exist_ok=True)
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE_FILE)
        with os.fdopen(handle, "wb") as file:
            file.write(data)
    except OSError as error:
        raise BackupError(f"Can't write {path}: {error}") from error
