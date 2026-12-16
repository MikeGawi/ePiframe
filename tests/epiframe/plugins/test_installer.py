import io
import json
import stat
import zipfile
from pathlib import Path

import pytest
import requests
import requests_mock as requests_mock_module

from epiframe.core.files import try_lock
from epiframe.plugins import installer
from epiframe.plugins.catalog import Entry
from epiframe.plugins.installer import (
    ARCHIVE_URL,
    MARKER,
    Installed,
    Installer,
    InstallError,
    check_plugin,
    download,
    extract,
    installed_plugin,
    keep_data,
    source_requires,
    swap,
)

TOP = "MikeGawi-decor_ePiframe-1a2b3c4"
PLUGIN = "from epiframe.plugins.base import Plugin as Base\n\n\nclass Plugin(Base):\n"
ENTRY = Entry(
    name="decor_ePiframe",
    url="https://github.com/MikeGawi/decor_ePiframe",
    owner="MikeGawi",
    repo="decor_ePiframe",
    author="MikeGawi",
    description="Borders",
    types=("overlay",),
    services=(),
    epiframe="2.0",
)
URL = ARCHIVE_URL.format(owner="MikeGawi", repo="decor_ePiframe")
VERSION = "2.4.0"


def archive(
    files: dict[str, str], top: str = TOP, links: dict[str, str] | None = None
) -> bytes:
    """A ZIP archive like GitHub's: the files in one top folder."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zip_file:
        zip_file.writestr(f"{top}/", "")
        for name, content in files.items():
            zip_file.writestr(f"{top}/{name}" if top else name, content)
        for name, link_target in (links or {}).items():
            info = zipfile.ZipInfo(f"{top}/{name}")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zip_file.writestr(info, link_target)
    return data.getvalue()


def plugin_files(requires: str = "2.0", **extra: str) -> dict[str, str]:
    return {
        "_plugin.py": f'{PLUGIN}    requires = "{requires}"\n',
        "config.cfg": "[Plugin]\nis_enabled=0\n",
        "default/config.default": "[Plugin]\nis_enabled=0\n",
        **extra,
    }


def write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


# ------------------------------------------------------------------ installed


def test_not_installed(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()

    assert installed_plugin(tmp_path, "empty") is None
    assert installed_plugin(tmp_path, "missing") is None


def test_installed_by_hand(tmp_path: Path) -> None:
    folder = tmp_path / "decor_ePiframe"
    (folder / ".git").mkdir(parents=True)
    (folder / "_plugin.py").write_text(PLUGIN)
    (folder / MARKER).write_text("{damaged")

    assert installed_plugin(tmp_path, "decor_ePiframe") == Installed(folder, git=True)


def test_installed_by_the_installer(tmp_path: Path) -> None:
    folder = tmp_path / "decor_ePiframe"
    folder.mkdir()
    (folder / "_plugin.py").write_text(PLUGIN)
    marker = {"url": ENTRY.url, "commit": "1a2b3c4", "installed": "2026-12-15T10:00:00"}
    (folder / MARKER).write_text(json.dumps(marker))

    found = installed_plugin(tmp_path, "decor_ePiframe")

    assert found is not None
    assert (found.url, found.commit, found.git) == (ENTRY.url, "1a2b3c4", False)
    assert found.installed is not None
    assert found.installed.hour == 10


# ------------------------------------------------------------------- download


def test_download(tmp_path: Path, requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(URL, content=b"zip")

    download(requests.Session(), URL, tmp_path / "a.zip")

    assert (tmp_path / "a.zip").read_bytes() == b"zip"
    assert (
        requests_mock.request_history[-1].headers["Accept"]
        == "application/vnd.github+json"
    )


def test_download_error(
    tmp_path: Path, requests_mock: requests_mock_module.Mocker
) -> None:
    requests_mock.get(URL, status_code=404)

    with pytest.raises(InstallError, match="GitHub answered 404"):
        download(requests.Session(), URL, tmp_path / "a.zip")


def test_no_connection(
    tmp_path: Path, requests_mock: requests_mock_module.Mocker
) -> None:
    requests_mock.get(URL, exc=requests.ConnectionError("offline"))

    with pytest.raises(InstallError, match="No connection to GitHub: offline"):
        download(requests.Session(), URL, tmp_path / "a.zip")


def test_too_big_download(
    tmp_path: Path,
    requests_mock: requests_mock_module.Mocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(installer, "LARGEST_ARCHIVE", 100)
    monkeypatch.setattr(installer, "CHUNK", 60)
    requests_mock.get(URL, content=b"x" * 101)

    with pytest.raises(InstallError, match="The archive is bigger than 0 MB"):
        download(requests.Session(), URL, tmp_path / "a.zip")


# -------------------------------------------------------------------- extract


def test_extract(tmp_path: Path) -> None:
    zip_path = write(tmp_path / "a.zip", archive(plugin_files(), links={"l": "/etc"}))

    commit = extract(zip_path, tmp_path / "new")

    assert commit == "1a2b3c4"
    assert (tmp_path / "new/_plugin.py").read_text().startswith("from epiframe")
    assert (tmp_path / "new/default/config.default").is_file()
    assert not (tmp_path / "new/l").exists()  # links are left out


def test_folders_of_the_archive(tmp_path: Path) -> None:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zip_file:
        zip_file.writestr(f"{TOP}/assets/", "")
        zip_file.writestr(f"{TOP}/assets/a.png", "png")
    zip_path = write(tmp_path / "a.zip", data.getvalue())

    extract(zip_path, tmp_path / "new")

    assert (tmp_path / "new/assets/a.png").read_text() == "png"


@pytest.mark.parametrize(
    ("files", "top", "message"),
    [
        ({"a/x": "", "b/x": ""}, "", "one top folder"),
        ({"../x": ""}, TOP, "A path out of the plugin folder"),
        ({"a\\..\\x": ""}, TOP, "A path out of the plugin folder"),
    ],
)
def test_wrong_archives(
    tmp_path: Path, files: dict[str, str], top: str, message: str
) -> None:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zip_file:
        for name, content in files.items():
            zip_file.writestr(f"{top}/{name}" if top else name, content)
    zip_path = write(tmp_path / "a.zip", data.getvalue())

    with pytest.raises(InstallError, match=message):
        extract(zip_path, tmp_path / "new")


def test_absolute_path(tmp_path: Path) -> None:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zip_file:
        zip_file.writestr(zipfile.ZipInfo("/etc/passwd"), "x")
    zip_path = write(tmp_path / "a.zip", data.getvalue())

    with pytest.raises(InstallError, match="A path out of the plugin folder"):
        extract(zip_path, tmp_path / "new")


def test_too_big_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installer, "LARGEST_CONTENT", 10)
    zip_path = write(tmp_path / "a.zip", archive({"big": "x" * 11}))

    with pytest.raises(InstallError, match="bigger than 0 MB unpacked"):
        extract(zip_path, tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_not_a_zip(tmp_path: Path) -> None:
    with pytest.raises(InstallError, match="Not a ZIP archive"):
        extract(write(tmp_path / "a.zip", b"<html>"), tmp_path / "new")


# --------------------------------------------------------------------- checks


@pytest.mark.parametrize(
    ("source", "requires"),
    [
        ('class Plugin:\n    requires = "2.4"\n', "2.4"),
        ('class Plugin:\n    requires: str = "2.1"\n', "2.1"),
        ('class Plugin:\n    name = "x"\n    requires = "2.2"\n', "2.2"),
        ("class Plugin:\n    requires = VERSION\n", ""),
        ("class Plugin:\n    requires: str\n", ""),
        ('class Plugin:\n    requires = other = "2.4"\n', ""),
        ('class Plugin:\n    version = "2.4"\n', ""),
        ("class Plugin:\n    def x(self): pass\n", ""),
        ('class Other:\n    requires = "2.4"\n', ""),
        ('requires = "2.4"\n', ""),
        ("class Plugin(:\n", ""),
    ],
)
def test_source_requires(source: str, requires: str) -> None:
    assert source_requires(source) == requires


def test_check_plugin(tmp_path: Path) -> None:
    with pytest.raises(InstallError, match=r"Not an ePiframe plugin: no _plugin\.py"):
        check_plugin(tmp_path, VERSION)
    (tmp_path / "_plugin.py").write_text(f'{PLUGIN}    requires = "2.5"\n')
    with pytest.raises(InstallError, match=r"needs ePiframe 2\.5 or newer"):
        check_plugin(tmp_path, VERSION)
    check_plugin(tmp_path, "2.5.0")


# ----------------------------------------------------------------------- swap


def test_keep_data(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    for folder in (old, new):
        (folder / "default").mkdir(parents=True)
        (folder / "config.cfg").write_text(f"[Plugin]\n# {folder.name}\n")
        (folder / "_plugin.py").write_text(folder.name)
        (folder / "default/config.default").write_text(folder.name)
    (old / "oauth_token.json").write_text("token")
    (old / "cache").mkdir()
    (old / "cache/a.json").write_text("{}")
    (old / "removed.py").write_text("old code")
    (old / "__pycache__").mkdir()
    (old / MARKER).write_text("{}")

    keep_data(old, new)

    assert (new / "config.cfg").read_text() == "[Plugin]\n# old\n"
    assert (new / "oauth_token.json").read_text() == "token"
    assert (new / "cache/a.json").read_text() == "{}"
    assert (new / "_plugin.py").read_text() == "new"
    assert (new / "default/config.default").read_text() == "new"
    assert not (new / "removed.py").exists()
    assert not (new / "__pycache__").exists()
    assert not (new / MARKER).exists()
    assert (old / "oauth_token.json").exists()  # copied


def test_swap(tmp_path: Path) -> None:
    target, new = tmp_path / "plugin", tmp_path / "new"
    new.mkdir()
    (new / "v").write_text("1")

    swap(target, new, tmp_path / "old")
    assert (target / "v").read_text() == "1"

    new.mkdir()
    (new / "v").write_text("2")
    swap(target, new, tmp_path / "old")
    assert (target / "v").read_text() == "2"
    assert not (tmp_path / "old").exists()


def test_failed_swap_puts_the_old_back(tmp_path: Path) -> None:
    target = tmp_path / "plugin"
    target.mkdir()
    (target / "v").write_text("1")

    with pytest.raises(OSError, match="No such file"):
        swap(target, tmp_path / "missing", tmp_path / "old")
    assert (target / "v").read_text() == "1"


def test_failed_first_swap(tmp_path: Path) -> None:
    with pytest.raises(OSError, match="No such file"):
        swap(tmp_path / "plugin", tmp_path / "missing", tmp_path / "old")
    assert not (tmp_path / "plugin").exists()


# ------------------------------------------------------------------ installer


@pytest.fixture
def plugins(tmp_path: Path) -> Path:
    folder = tmp_path / "plugins"
    folder.mkdir()
    return folder


def frame_installer(plugins: Path) -> Installer:
    return Installer(plugins, requests.Session(), VERSION)


def test_install(plugins: Path, requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(URL, content=archive(plugin_files()))

    result = frame_installer(plugins).install(ENTRY)

    folder = plugins / "decor_ePiframe"
    assert result == installer.Result(folder, "1a2b3c4", False, False)
    assert (folder / "_plugin.py").is_file()
    found = installed_plugin(plugins, "decor_ePiframe")
    assert found is not None
    assert (found.url, found.commit) == (ENTRY.url, "1a2b3c4")
    assert [item.name for item in (plugins / ".installer").iterdir()] == ["lock"]


def test_update(plugins: Path, requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(URL, content=archive(plugin_files()))
    frame_installer(plugins).install(ENTRY)
    folder = plugins / "decor_ePiframe"
    (folder / "config.cfg").write_text("[Plugin]\nis_enabled=1\n")
    (folder / "cache.json").write_text("{}")
    new = plugin_files(**{"requirements.txt": "quotes==1.0\n"})
    requests_mock.get(URL, content=archive(new, top="MikeGawi-decor_ePiframe-5d6e7f8"))

    result = frame_installer(plugins).install(ENTRY)

    assert (result.commit, result.updated, result.requirements) == (
        "5d6e7f8",
        True,
        True,
    )
    assert (folder / "config.cfg").read_text() == "[Plugin]\nis_enabled=1\n"
    assert (folder / "cache.json").is_file()


def test_unsupported_plugin(plugins: Path) -> None:
    entry = Entry(**{**ENTRY.__dict__, "epiframe": "2.5"})

    with pytest.raises(InstallError, match=r"decor_ePiframe: it needs ePiframe 2\.5"):
        frame_installer(plugins).install(entry)


def test_too_new_code(
    plugins: Path, requests_mock: requests_mock_module.Mocker
) -> None:
    requests_mock.get(URL, content=archive(plugin_files(requires="2.9")))

    with pytest.raises(InstallError, match=r"needs ePiframe 2\.9"):
        frame_installer(plugins).install(ENTRY)
    assert not (plugins / "decor_ePiframe").exists()
    assert [item.name for item in (plugins / ".installer").iterdir()] == ["lock"]


def test_git_checkout(plugins: Path) -> None:
    (plugins / "decor_ePiframe/.git").mkdir(parents=True)
    with pytest.raises(InstallError, match="git checkout: update it with git"):
        frame_installer(plugins).install(ENTRY)
    with pytest.raises(InstallError, match="git checkout"):
        frame_installer(plugins).remove("decor_ePiframe")


def test_another_installation(plugins: Path) -> None:
    (plugins / ".installer").mkdir()
    with try_lock(plugins / ".installer/lock") as held:
        assert held
        with pytest.raises(InstallError, match="Another plugin installation"):
            frame_installer(plugins).install(ENTRY)


def test_leftovers_cleaned(
    plugins: Path, requests_mock: requests_mock_module.Mocker
) -> None:
    (plugins / ".installer/new").mkdir(parents=True)
    (plugins / ".installer/plugin.zip").write_text("old")
    requests_mock.get(URL, content=archive(plugin_files()))

    frame_installer(plugins).install(ENTRY)

    assert (plugins / "decor_ePiframe/_plugin.py").is_file()


def test_folder_not_writable(
    plugins: Path,
    requests_mock: requests_mock_module.Mocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests_mock.get(URL, content=archive(plugin_files()))

    def refused(*_: object) -> None:
        raise PermissionError("Permission denied")

    monkeypatch.setattr(installer, "swap", refused)

    with pytest.raises(InstallError, match="can't be changed: Permission denied"):
        frame_installer(plugins).install(ENTRY)


def test_default_session(plugins: Path) -> None:
    assert str(Installer(plugins).session.headers["User-Agent"]).startswith("ePiframe/")


def test_remove(plugins: Path, requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(URL, content=archive(plugin_files()))
    frame_installer(plugins).install(ENTRY)

    frame_installer(plugins).remove("decor_ePiframe")

    assert not (plugins / "decor_ePiframe").exists()
    assert [item.name for item in (plugins / ".installer").iterdir()] == ["lock"]


def test_remove_missing(plugins: Path) -> None:
    with pytest.raises(InstallError, match="No plugin folder 'decor_ePiframe'"):
        frame_installer(plugins).remove("decor_ePiframe")


def test_remove_refused(plugins: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (plugins / "decor_ePiframe").mkdir()

    def refused(*_: object) -> None:
        raise PermissionError("Permission denied")

    monkeypatch.setattr(Path, "rename", refused)

    with pytest.raises(InstallError, match="can't be removed: Permission denied"):
        frame_installer(plugins).remove("decor_ePiframe")
