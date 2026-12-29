import dataclasses
import stat
from pathlib import Path

import pytest
import requests_mock as requests_mock_module

from epiframe.backup import BackupError, restore
from epiframe.backup.archive import Backup, PluginBackup, unpack
from epiframe.backup.make import collect
from epiframe.backup.restore import Plan, Target, check, summary
from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.config.property import ConfigProperty, CrossCheck
from epiframe.core.first_setup import FirstSetup
from epiframe.plugins.catalog import Catalog
from epiframe.users.store import Users
from tests.epiframe.backup.conftest import (
    FAST_HASH,
    ORDER,
    PASSWORD,
    TILES,
    TOKEN,
    MakeFrame,
)
from tests.epiframe.plugins.test_installer import ENTRY, URL, archive, plugin_files

CATALOG = Catalog([ENTRY])


@pytest.fixture
def backup(frame: Target) -> Backup:
    return collect(frame.config, frame.plugins, frame.users, logins=True)


@pytest.fixture
def new(backup: Backup, make_frame: MakeFrame) -> Target:
    """Another frame (a new card), the working folder now."""
    return make_frame("new")


def settings(target: Target) -> ConfigManager:
    return ConfigManager(target.config.path, paths.CONFIG_FILE_DEFAULT)


def changed(backup: Backup, **entries: str) -> Backup:
    """``backup`` with other values of the settings."""
    lines = backup.config.splitlines()
    text = [
        f"{name}={entries[name]}"
        if (name := line.partition("=")[0]) in entries
        else line
        for line in lines
    ]
    return dataclasses.replace(backup, config="\n".join(text) + "\n")


# ------------------------------------------------------------------------ check


def test_check_changes_nothing(backup: Backup, new: Target) -> None:
    before = new.config.path.read_text()
    plan = check(backup, new)
    assert (plan.present, plan.missing) == ((), ("decor_ePiframe", "spotify"))
    assert plan.users == ("ann",)
    assert plan.notes == ()
    assert new.config.path.read_text() == before
    assert not new.plugins.exists()
    assert not new.users.exists()
    assert not Path("drive_key.json").exists()


def test_summary(backup: Backup, new: Target, frame: Target) -> None:
    text = "\n".join(summary(check(backup, new)))
    assert (
        "install from the catalog, with their settings: decor_ePiframe, spotify" in text
    )
    assert "users are replaced with: ann" in text
    assert "Google Drive key" in text
    assert "Logins of plugins: spotify" in text
    assert "that get their settings" not in text
    text = "\n".join(summary(check(backup, frame)))
    assert "that get their settings: decor_ePiframe, spotify" in text
    assert "catalog" not in text


def test_summary_without_logins(frame: Target) -> None:
    plain = collect(frame.config, frame.plugins, frame.users)
    text = "\n".join(summary(check(plain, frame)))
    assert "users" not in text
    assert "Google Drive" not in text
    assert "Logins" not in text


def test_summary_of_no_users(backup: Backup, new: Target, tmp_path: Path) -> None:
    Users(tmp_path / "none.db")
    empty = dataclasses.replace(backup, users=(tmp_path / "none.db").read_bytes())
    assert "The WebUI users are removed: no login" in summary(check(empty, new))


@pytest.mark.parametrize("users", [b"text", b""])
def test_wrong_users(backup: Backup, new: Target, users: bytes) -> None:
    with pytest.raises(BackupError, match="users in the backup can't be read"):
        check(dataclasses.replace(backup, users=users), new)


def test_wrong_key(backup: Backup, new: Target) -> None:
    with pytest.raises(BackupError, match=r"Drive key in the backup: .*not JSON"):
        check(dataclasses.replace(backup, drive_key="x"), new)


def test_wrong_settings_file(backup: Backup, new: Target) -> None:
    with pytest.raises(BackupError, match="settings can't be read"):
        check(dataclasses.replace(backup, config="no section"), new)


def test_newer_version(
    backup: Backup, new: Target, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(restore, "__version__", "2.5.0")
    newer = dataclasses.replace(
        backup, version="2.6.0", config=backup.config + "[New]\nnew_entry=1\n"
    )
    version, entries = check(newer, new).notes
    assert "newer ePiframe (v2.6.0)" in version
    assert entries.endswith("are left out: new_entry")


# --------------------------------------------------------------------- settings


def plan_config(plan: Plan, tmp_path: Path) -> ConfigManager:
    file = tmp_path / "plan.cfg"
    file.write_text(plan.config)
    return ConfigManager(file, paths.CONFIG_FILE_DEFAULT)


def test_program_not_here(backup: Backup, new: Target, tmp_path: Path) -> None:
    Path("photos").mkdir(exist_ok=True)
    plan = check(changed(backup, photo_convert_path="/not/here"), new)
    (note,) = plan.notes
    assert note.startswith("photo_convert_path gets its default value: ")
    assert plan_config(plan, tmp_path).get("photo_convert_path") == "."


def test_photo_folder_that_cannot_be_made(
    backup: Backup, new: Target, tmp_path: Path
) -> None:
    (tmp_path / "file").touch()
    plan = check(changed(backup, local_path=str(tmp_path / "file" / "photos")), new)
    (note,) = plan.notes
    assert note.startswith("local_path gets its default value: ")
    assert plan_config(plan, tmp_path).get("local_path") == "photos"


DRIVE = {"use_drive": "1", "drive_folders": "0B-folder_id_1234567890"}


def test_no_drive_key(backup: Backup, new: Target, tmp_path: Path) -> None:
    keyless = dataclasses.replace(changed(backup, **DRIVE), drive_key=None)
    plan = check(keyless, new)
    (note,) = plan.notes
    assert note.startswith("use_drive is turned off: drive_key_file")
    assert plan_config(plan, tmp_path).getint("use_drive") == 0


def test_drive_key_of_this_frame(
    backup: Backup, make_frame: MakeFrame, tmp_path: Path
) -> None:
    (tmp_path / "my.json").touch()
    mine = str(tmp_path / "my.json")
    target = make_frame("other", drive_key_file=mine)
    keyless = dataclasses.replace(changed(backup, **DRIVE), drive_key=None)
    plan = check(keyless, target)
    assert plan.notes == ()
    assert plan_config(plan, tmp_path).get("drive_key_file") == mine


def test_drive_key_goes_where_this_frame_has_it(
    backup: Backup, new: Target, tmp_path: Path
) -> None:
    elsewhere = str(tmp_path / "elsewhere")
    plan = check(changed(backup, **DRIVE, drive_key_file=elsewhere), new)
    assert plan.notes == ()
    assert plan_config(plan, tmp_path).get("drive_key_file") == "drive_key.json"


def test_warning_is_no_problem(new: Target) -> None:
    new.config.set("icons_position", "1")
    entry = dataclasses.replace(
        new.config.get_property("icons_position"),
        cross_check=CrossCheck(lambda _: 1 / 0, (), warning=True),
    )
    assert restore._fit_entry(new.config, entry) == ""


def test_settings_that_cannot_be_made_right(
    new: Target, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ConfigManager, "get_default", lambda self, name: "/not/here")
    new.config.set("photo_convert_path", "/wrong")
    entry: ConfigProperty = new.config.get_property("photo_convert_path")
    with pytest.raises(BackupError, match="settings can't be used here"):
        restore._fit_entry(new.config, entry)


def test_settings_error_goes_through(
    backup: Backup, new: Target, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> str:
        raise BackupError("no way")

    monkeypatch.setattr(restore, "_fit_entry", refuse)
    with pytest.raises(BackupError, match=r"^no way$"):
        check(backup, new)


# ---------------------------------------------------------------------- restore


def test_restore_on_a_new_card(
    backup: Backup,
    new: Target,
    before_restore: Path,
    requests_mock: requests_mock_module.Mocker,
) -> None:
    files = plugin_files(**{"requirements.txt": "x"})
    requests_mock.get(URL, content=archive(files))
    plugins = (
        PluginBackup("decor_ePiframe", "", "[Plugin]\nis_enabled=1\n"),
        backup.plugins[1],
    )
    backup = dataclasses.replace(backup, plugins=plugins)

    outcome = restore.restore(check(backup, new), new, lambda: CATALOG)

    assert outcome.installed == outcome.packages == ["decor_ePiframe"]
    assert "not in the catalog" in outcome.failed["spotify"]
    assert outcome.changed == []
    assert settings(new).getint("slide_interval") == 777
    assert (new.plugins / "order.cfg").read_text() == ORDER
    assert (new.plugins / "tiles.cfg").read_text() == TILES
    # the settings win over the ones of the installed plugin
    decor = new.plugins / "decor_ePiframe"
    assert (decor / "_plugin.py").is_file()
    assert "is_enabled=1" in (decor / "config.cfg").read_text()
    # those of a plugin that can't be installed wait for it
    token = new.plugins / "spotify" / "oauth_token.json"
    assert token.read_text() == TOKEN
    private = (token, new.users, Path("drive_key.json"), before_restore)
    assert {stat.S_IMODE(file.stat().st_mode) for file in private} == {0o600}
    assert Users(new.users, FAST_HASH).authenticate("ann", PASSWORD)
    # what was there before
    assert outcome.saved == before_restore
    assert unpack(before_restore.read_bytes()).plugins == ()


def test_restore_over_the_same_frame(
    backup: Backup, frame: Target, before_restore: Path
) -> None:
    FirstSetup().path.touch()
    (frame.plugins / "spotify" / "config.cfg").write_text("changed")
    (frame.plugins / "other").mkdir()
    (frame.plugins / "other" / "_plugin.py").touch()
    frame.config.set("slide_interval", "200")
    frame.config.save()
    Users(frame.users, FAST_HASH).add("bob", PASSWORD)

    def never() -> Catalog:
        raise AssertionError("nothing to install")

    outcome = restore.restore(check(backup, frame), frame, never)

    assert outcome.changed == ["decor_ePiframe", "spotify"]
    assert settings(frame).getint("slide_interval") == 777
    assert "is_enabled=1" in (frame.plugins / "spotify" / "config.cfg").read_text()
    assert (frame.plugins / "spotify" / "now_playing.json").is_file()
    assert (frame.plugins / "other" / "_plugin.py").is_file()
    assert [user.username for user in Users(frame.users).all()] == ["ann"]
    assert not FirstSetup().pending
    # undone with the backup of the state before
    undo = unpack(before_restore.read_bytes())
    restore.restore(check(undo, frame), frame, lambda: CATALOG)
    assert settings(frame).getint("slide_interval") == 200
    assert [user.username for user in Users(frame.users).all()] == ["ann", "bob"]


def test_restore_without_logins_keeps_them(frame: Target) -> None:
    plain = collect(frame.config, frame.plugins, frame.users)
    key = Path("drive_key.json").read_text()
    restore.restore(check(plain, frame), frame)
    assert Users(frame.users).login_needed()
    assert (frame.plugins / "spotify" / "oauth_token.json").read_text() == TOKEN
    assert Path("drive_key.json").read_text() == key


def only_decor(backup: Backup, url: str) -> Backup:
    return dataclasses.replace(backup, plugins=(PluginBackup("decor_ePiframe", url),))


@pytest.mark.parametrize(
    ("url", "catalog", "reason"),
    [
        ("https://github.com/other/decor_ePiframe", CATALOG, "not in the catalog"),
        ("", Catalog([], error="No connection"), "No connection"),
    ],
)
def test_plugin_not_in_the_catalog(
    backup: Backup, new: Target, url: str, catalog: Catalog, reason: str
) -> None:
    plan = check(only_decor(backup, url), new)
    outcome = restore.restore(plan, new, lambda: catalog)
    assert reason in outcome.failed["decor_ePiframe"]


def test_plugin_not_installed(
    backup: Backup, new: Target, requests_mock: requests_mock_module.Mocker
) -> None:
    requests_mock.get(URL, status_code=404)
    plan = check(only_decor(backup, ENTRY.url), new)
    outcome = restore.restore(plan, new, lambda: CATALOG)
    assert "GitHub answered 404" in outcome.failed["decor_ePiframe"]
    assert not new.has_plugin("decor_ePiframe")


def test_plugin_without_packages(
    backup: Backup, new: Target, requests_mock: requests_mock_module.Mocker
) -> None:
    requests_mock.get(URL, content=archive(plugin_files()))
    plan = check(only_decor(backup, ENTRY.url), new)
    outcome = restore.restore(plan, new, lambda: CATALOG)
    assert (outcome.installed, outcome.packages) == (["decor_ePiframe"], [])


def test_restored_in_part(backup: Backup, new: Target, before_restore: Path) -> None:
    plan = check(backup, new)
    new.plugins.touch()  # a file in the place of the folder
    with pytest.raises(BackupError, match=f"only in part.*{before_restore}"):
        restore.restore(plan, new)
    assert settings(new).getint("slide_interval") != 777


def test_restore_the_cadence(frame: Target) -> None:
    cadence = "[Cadence]\ncadence=instead\n"
    (frame.plugins / "cadence_spotify.cfg").write_text(cadence)
    backup = collect(frame.config, frame.plugins, frame.users)
    (frame.plugins / "cadence_spotify.cfg").unlink()

    restore.restore(check(backup, frame), frame)

    assert (frame.plugins / "cadence_spotify.cfg").read_text() == cadence
