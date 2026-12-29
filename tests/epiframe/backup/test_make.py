import stat
import tempfile
from pathlib import Path

import pytest

from epiframe.backup import BackupError, make
from epiframe.backup.archive import Backup, PluginBackup, unpack
from epiframe.backup.make import collect, file_name, save
from epiframe.backup.restore import Target
from tests.epiframe.backup.conftest import (
    ORDER,
    PLUGIN_URL,
    TILES,
    TOKEN,
    MakeFrame,
)

SPOTIFY_CONFIG = "[Plugin]\nis_enabled=1\n"
CADENCE = "[Cadence]\ncadence=between\n"


def of(target: Target, logins: bool = False) -> Backup:
    return collect(target.config, target.plugins, target.users, logins)


def test_without_logins(frame: Target) -> None:
    frame.config.set("slide_interval", "999")  # not saved: not in the backup
    backup = of(frame)
    assert "slide_interval=777\n" in backup.config
    assert "token=1:telegram\n" in backup.config
    assert (backup.order, backup.tiles) == (ORDER, TILES)
    assert backup.plugins == (
        PluginBackup("decor_ePiframe", PLUGIN_URL),
        PluginBackup("spotify", "", SPOTIFY_CONFIG),
    )
    assert not backup.logins


def test_with_logins(frame: Target) -> None:
    backup = of(frame, logins=True)
    assert backup.plugins[1].token == TOKEN
    assert backup.users == frame.users.read_bytes()
    assert backup.drive_key == Path("drive_key.json").read_text()


def test_settings_of_a_plugin_not_here(make_frame: MakeFrame) -> None:
    target = make_frame()
    (target.plugins / "later").mkdir(parents=True)
    (target.plugins / "later" / "config.cfg").write_text(SPOTIFY_CONFIG)
    assert of(target).plugins == (PluginBackup("later", "", SPOTIFY_CONFIG),)


def test_empty_frame(make_frame: MakeFrame) -> None:
    backup = of(make_frame(), logins=True)
    assert (backup.order, backup.tiles, backup.plugins) == ("", "", ())
    assert not backup.logins


def test_unreadable_file(frame: Target) -> None:
    (frame.plugins / "tiles.cfg").write_bytes(b"\xff")
    with pytest.raises(BackupError, match="can't be read"):
        of(frame)


def test_file_name() -> None:
    assert file_name(now=0).startswith("epiframe-backup-19")
    assert file_name().endswith(".zip")
    assert file_name("password").endswith(".zip.encrypted")


def test_save_is_private(frame: Target, tmp_path: Path) -> None:
    target = tmp_path / "my.zip"
    target.touch(0o644)
    backup = of(frame)
    assert save(backup, target) == target
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert unpack(target.read_bytes()) == backup


def test_save_where_not_allowed(
    frame: Target, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = make._write

    def refuse(data: bytes, target: Path) -> Path:
        if target.parent.name == "locked":
            raise PermissionError
        return write(data, target)

    monkeypatch.setattr(make, "_write", refuse)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    saved = save(of(frame), tmp_path / "locked" / "my.zip")
    assert saved == tmp_path / "my.zip"
    assert saved.is_file()


def test_save_error(frame: Target, tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="can't be saved"):
        save(of(frame), tmp_path / "missing" / "my.zip")


def test_cadence_of_a_plugin(frame: Target) -> None:
    (frame.plugins / "cadence_spotify.cfg").write_text(CADENCE)

    assert of(frame).plugins[1] == PluginBackup(
        "spotify", "", SPOTIFY_CONFIG, None, CADENCE
    )
