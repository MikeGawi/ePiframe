import stat
from pathlib import Path

import pytest

from epiframe.backup import BackupError
from epiframe.backup.archive import Backup, PluginBackup
from epiframe.backup.extract import extract

BACKUP = Backup(
    version="v2.5.0",
    created="2026-12-22T10:00:00",
    config="[General]\nslide_interval=777\n",
    tiles="[spotify]\n",
    plugins=(PluginBackup("spotify", "", "[Plugin]\n", '{"access_token": "abc"}'),),
    users=b"SQLite format 3\x00",
)


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_extract(tmp_path: Path) -> None:
    folder = tmp_path / "new" / "backup"

    names = extract(BACKUP, folder)

    assert names == [
        "backup.json",
        "config.cfg",
        "plugins/tiles.cfg",
        "users.db",
        "plugins/spotify/config.cfg",
        "plugins/spotify/oauth_token.json",
    ]  # no empty order, no Google Drive key: not in the backup
    assert (folder / "config.cfg").read_text() == BACKUP.config
    assert (folder / "users.db").read_bytes() == BACKUP.users
    assert '"version": "v2.5.0"' in (folder / "backup.json").read_text()
    assert mode(folder) == 0o700
    assert mode(folder / "plugins" / "spotify") == 0o700
    assert all(mode(path) == 0o600 for path in folder.rglob("*") if path.is_file())


def test_extract_into_an_empty_folder(tmp_path: Path) -> None:
    folder = tmp_path / "empty"
    folder.mkdir(mode=0o755)

    extract(BACKUP, folder)

    assert mode(folder) == 0o700


@pytest.mark.parametrize("existing", ["folder", "file"])
def test_extract_refuses_what_exists(tmp_path: Path, existing: str) -> None:
    target = tmp_path / "there"
    if existing == "folder":
        target.mkdir()
        (target / "keep.txt").write_text("mine")
    else:
        target.write_text("mine")

    with pytest.raises(BackupError, match="isn't an empty folder"):
        extract(BACKUP, target)


def test_extract_without_rights(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    try:
        with pytest.raises(BackupError, match="Can't make the folder"):
            extract(BACKUP, locked / "backup")
    finally:
        locked.chmod(0o700)


def test_extract_write_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_arguments: object) -> int:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("os.open", full)

    with pytest.raises(BackupError, match=r"Can't write .*backup\.json: .*No space"):
        extract(BACKUP, tmp_path / "backup")
