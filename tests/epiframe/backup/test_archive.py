import io
import json
import zipfile
from typing import Any

import pytest

from epiframe.backup import BackupError, archive, crypto
from epiframe.backup.archive import Backup, PluginBackup, pack, unpack
from epiframe.backup.crypto import PasswordNeeded

PASSWORD = "pass żółw"  # noqa: S105 (test)
BACKUP = Backup(
    version="2.5.0",
    created="2026-12-20T10:00:00+01:00",
    config="[General]\nlanguage=pl\n",
    order="plugins.one\n",
    tiles="[one]\nsize=1x1\n",
    plugins=(PluginBackup("one", "https://x", "[Plugin]\n", "{}"), PluginBackup("two")),
    users=b"\x00db",
    drive_key="{}",
)
MANIFEST: dict[str, Any] = {
    "format": 1,
    "version": "2.5.0",
    "created": "now",
    "plugins": [],
}


def zipped(manifest: Any = MANIFEST, **files: str) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as file:
        file.writestr("backup.json", json.dumps(manifest))
        for name, content in files.items():
            file.writestr(name.replace("_cfg", ".cfg"), content)
    return data.getvalue()


@pytest.fixture(autouse=True)
def fast_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(crypto, "COST", 2**4)


@pytest.mark.parametrize("password", ["", PASSWORD])
def test_round_trip(password: str) -> None:
    data = pack(BACKUP, password)
    assert crypto.encrypted(data) is bool(password)
    assert unpack(data, password) == BACKUP


def test_password_not_needed() -> None:
    assert unpack(pack(BACKUP), PASSWORD) == BACKUP


def test_encrypted_shows_nothing() -> None:
    data = pack(BACKUP, PASSWORD)
    assert b"config.cfg" not in data
    assert pack(BACKUP, PASSWORD) != data  # a new salt and nonce every time


def test_password_missing() -> None:
    with pytest.raises(PasswordNeeded, match="password is needed"):
        unpack(pack(BACKUP, PASSWORD))


@pytest.mark.parametrize(
    "data",
    [
        pack(BACKUP, "other")[:-1],
        pack(BACKUP, "other"),
        crypto.MAGIC + b"short",
    ],
)
def test_wrong_password_or_damaged(data: bytes) -> None:
    with pytest.raises(BackupError, match="Wrong password, or the backup is damaged"):
        unpack(data, PASSWORD)


def test_logins() -> None:
    assert BACKUP.logins
    assert not Backup("2.5", "now", "").logins


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"text", "not a backup of ePiframe"),
        (zipped([]), "not a backup of ePiframe"),
        (zipped({}), "not a backup of ePiframe"),
        (zipped(MANIFEST | {"format": 2, "version": "3.0"}), r"newer ePiframe \(3.0\)"),
        (zipped(MANIFEST | {"format": "x"}), "is damaged"),
        (zipped(), "has no config.cfg"),
        (zipped({"format": 1}, config_cfg=""), "is damaged"),
        (
            zipped(MANIFEST | {"plugins": [{"folder": "../x"}]}, config_cfg=""),
            "wrong name of a plugin folder",
        ),
        (zipped(MANIFEST | {"plugins": [{"folder": "x"}]}, config_cfg=""), "damaged"),
    ],
)
def test_not_a_good_backup(data: bytes, message: str) -> None:
    with pytest.raises(BackupError, match=message):
        unpack(data)


def test_size_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    data = zipped(config_cfg="x" * 5000)
    monkeypatch.setattr(archive, "LARGEST", len(data) - 1)
    with pytest.raises(BackupError, match="too big"):
        unpack(data)
    # a small file that unpacks to a big one
    small = io.BytesIO()
    with zipfile.ZipFile(small, "w", zipfile.ZIP_DEFLATED) as file:
        file.writestr("backup.json", json.dumps(MANIFEST))
        file.writestr("config.cfg", "x" * 100_000)
    monkeypatch.setattr(archive, "LARGEST", 5000)
    assert len(small.getvalue()) < 5000
    with pytest.raises(BackupError, match="too big"):
        unpack(small.getvalue())
