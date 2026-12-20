"""A frame with plugins, tiles, users and a Google Drive key in ``tmp_path``."""

import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from epiframe.backup.restore import Target
from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.users.store import Users
from tests.helpers.service_account import write_key

PASSWORD = "secret"  # noqa: S105 (test)
FAST_HASH = "scrypt:1024:8:1"
PLUGIN_URL = "https://github.com/MikeGawi/decor_ePiframe"
ORDER = "plugins.spotify\nplugins.decor_ePiframe\n"
TILES = "[spotify]\nsize=2x1\ncolumn=1\nrow=2\n"
TOKEN = '{"access_token": "abc"}'  # noqa: S105 (test)

MakeFrame = Callable[..., Target]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture(autouse=True)
def before_restore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    file = tmp_path / "data" / "before-restore.zip"
    monkeypatch.setattr(paths, "BEFORE_RESTORE_FILE", str(file))
    monkeypatch.setattr(paths, "SETUP_FILE", str(tmp_path / "setup.pending"))
    return file


@pytest.fixture
def make_frame(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MakeFrame:
    """``make_frame(name, **entries)``: an empty frame in its own folder, which
    becomes the working one (the paths of the settings are relative)."""

    def make(name: str = "frame", **entries: str) -> Target:
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.chdir(folder)
        config = ConfigManager(folder / "config.cfg", paths.CONFIG_FILE_DEFAULT)
        programs = {"convert_bin_path": sys.executable, "fbi_bin_path": sys.executable}
        for entry, value in (programs | entries).items():
            config.set(entry, value)
        config.save()
        return Target(config, folder / "plugins", folder / "users.db")

    return make


@pytest.fixture
def frame(make_frame: MakeFrame) -> Target:
    target = make_frame(slide_interval="777", token="1:telegram")  # noqa: S106
    write(target.plugins / "order.cfg", ORDER)
    write(target.plugins / "tiles.cfg", TILES)
    spotify, decor = target.plugins / "spotify", target.plugins / "decor_ePiframe"
    write(spotify / "_plugin.py", "")
    write(spotify / "config.cfg", "[Plugin]\nis_enabled=1\n")
    write(spotify / "oauth_token.json", TOKEN)
    write(spotify / "now_playing.json", "{}")
    write(decor / "_plugin.py", "")
    write(
        decor / ".epiframe_install.json",
        f'{{"url": "{PLUGIN_URL}", "commit": "1", "installed": "2026-12-20"}}',
    )
    write(target.plugins / ".installer" / "config.cfg", "no plugin")
    write(target.plugins / "notes" / "readme.txt", "no plugin")
    Users(target.users, FAST_HASH).add("ann", PASSWORD)
    write_key(Path(target.key_file))
    return target
