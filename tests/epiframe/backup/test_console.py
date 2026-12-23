from pathlib import Path

import pytest

from epiframe.backup import BackupError, console, crypto
from epiframe.backup.archive import unpack
from epiframe.backup.console import BackupConsole, outcome_lines
from epiframe.backup.restore import Outcome, Target
from epiframe.config import paths
from tests.epiframe.backup.conftest import PASSWORD


class Terminal:
    """The answers of the user and what was said."""

    def __init__(self) -> None:
        self.answers: list[str] = []
        self.passwords: list[str] = []
        self.said: list[str] = []

    @property
    def text(self) -> str:
        return "\n".join(self.said)


@pytest.fixture
def terminal() -> Terminal:
    return Terminal()


@pytest.fixture
def backups(
    frame: Target, terminal: Terminal, monkeypatch: pytest.MonkeyPatch
) -> BackupConsole:
    monkeypatch.setattr(crypto, "COST", 2**4)
    monkeypatch.setattr(paths, "PLUGINS_DIR", str(frame.plugins))
    monkeypatch.setattr(paths, "USERS_DB_FILE", str(frame.users))
    return BackupConsole(
        frame.config,
        lambda _: terminal.answers.pop(0),
        lambda _: terminal.passwords.pop(0),
        terminal.said.append,
    )


def test_backup(backups: BackupConsole, terminal: Terminal) -> None:
    assert backups.backup(None, logins=False, encrypt=False) == 0
    (saved,) = Path().glob("epiframe-backup-*.zip")
    assert not unpack(saved.read_bytes()).logins
    assert "Keep the file private" in terminal.text
    assert "also holds the logins" not in terminal.text


def test_backup_with_logins(
    backups: BackupConsole, terminal: Terminal, tmp_path: Path
) -> None:
    assert backups.backup(tmp_path / "my.zip", logins=True, encrypt=False) == 0
    assert unpack((tmp_path / "my.zip").read_bytes()).logins
    assert "also holds the logins" in terminal.text


def test_encrypted_backup(
    backups: BackupConsole, terminal: Terminal, tmp_path: Path
) -> None:
    file = tmp_path / "my.zip"
    terminal.passwords = [PASSWORD] * 3
    assert backups.backup(file, logins=True, encrypt=True) == 0
    assert "don't lose it" in terminal.text
    assert backups.restore(file, only_check=True, yes=False) == 0
    assert terminal.passwords == []


@pytest.mark.parametrize(
    ("passwords", "message"), [([""], "can't be empty"), (["a", "b"], "differ")]
)
def test_wrong_new_password(
    backups: BackupConsole, terminal: Terminal, passwords: list[str], message: str
) -> None:
    terminal.passwords = passwords
    with pytest.raises(BackupError, match=message):
        backups.backup(None, logins=False, encrypt=True)


def test_restore(
    backups: BackupConsole,
    terminal: Terminal,
    tmp_path: Path,
    frame: Target,
    before_restore: Path,
) -> None:
    file = tmp_path / "my.zip"
    backups.backup(file, logins=False, encrypt=False)
    frame.config.set("slide_interval", "200")
    frame.config.set("photo_convert_path", "/not/here")
    frame.config.save()
    other = tmp_path / "other.zip"
    backups.backup(other, logins=False, encrypt=False)

    assert backups.restore(other, only_check=True, yes=False) == 0
    assert "  ! photo_convert_path gets its default value" in terminal.text
    assert not before_restore.exists()

    terminal.answers = ["n"]
    assert backups.restore(file, only_check=False, yes=False) == 1
    assert "Nothing was changed" in terminal.text
    assert "slide_interval=200" in frame.config.path.read_text()

    terminal.answers = ["y"]
    assert backups.restore(file, only_check=False, yes=False) == 0
    assert "slide_interval=777" in frame.config.path.read_text()
    assert str(before_restore) in terminal.text
    assert backups.restore(file, only_check=False, yes=True) == 0


def test_restore_tells_about_the_plugins(
    backups: BackupConsole,
    terminal: Terminal,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    file = tmp_path / "my.zip"
    backups.backup(file, logins=False, encrypt=False)
    outcome = Outcome(file, installed=["one"])
    monkeypatch.setattr(console, "restore", lambda *_: outcome)
    assert backups.restore(file, only_check=False, yes=True) == 0
    assert "Plugin one installed" in terminal.said


def test_no_file(backups: BackupConsole, tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="can't be read"):
        backups.restore(tmp_path / "none.zip", only_check=False, yes=False)


def test_outcome_lines() -> None:
    outcome = Outcome(Path("x"), [], ["one"], {"two": "no"}, ["one"])
    installed, failed, packages = outcome_lines(outcome)
    assert installed == "Plugin one installed"
    assert failed == "Plugin two not installed: no"
    assert packages.startswith("one: needs Python packages, run sudo")


@pytest.mark.parametrize("logins", [True, False])
def test_extract(
    backups: BackupConsole, terminal: Terminal, tmp_path: Path, logins: bool
) -> None:
    file = tmp_path / "my.zip"
    terminal.passwords = [PASSWORD] * 3  # two for the backup, one for the extract
    backups.backup(file, logins=logins, encrypt=True)
    terminal.said.clear()

    assert backups.extract(file, tmp_path / "open") == 0

    assert (tmp_path / "open" / "config.cfg").is_file()
    assert (tmp_path / "open" / "users.db").is_file() is logins
    assert terminal.passwords == []
    assert "  config.cfg" in terminal.said
    assert f"delete the folder when done (rm -r {tmp_path / 'open'})" in terminal.text
    assert ("and the logins" in terminal.text) is logins
