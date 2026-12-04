import json
import logging
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from epiframe.config import paths
from epiframe.service import unclean
from epiframe.service.unclean import (
    BROKEN,
    BROKEN_USERS,
    SERVICE_WARNING,
    SHOWN_FOR,
    SYSTEM_WARNING,
    Reason,
    Unclean,
    boot_id,
    check_databases,
    intact,
    last_unclean,
    move_aside,
    started,
    stopped,
)

NOW = datetime(2026, 12, 4, 15, 14, 30).timestamp()


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records]


def marker() -> Path:
    return Path(paths.SERVICE_MARKER_FILE)


def database(path: Path) -> Path:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE t (a)")
        db.execute("INSERT INTO t VALUES (1)")
    return path


# ---------------------------------------------------------------- the marker


def test_boot_id(tmp_path: Path) -> None:
    (tmp_path / "boot_id").write_text("abc-123\n")

    assert boot_id(tmp_path / "boot_id") == "abc-123"
    assert boot_id(tmp_path / "missing") == ""


def test_boot_id_of_this_system() -> None:
    assert boot_id() == unclean.BOOT_ID_FILE.read_text().strip()


def test_clean_stop(caplog: pytest.LogCaptureFixture) -> None:
    assert started(boot="a") is None
    assert marker().read_text() == "a"

    stopped()

    assert not marker().exists()
    assert started(boot="b") is None  # after a clean shutdown and a boot
    assert messages(caplog) == []
    assert last_unclean() is None


def test_power_cut_or_hang(caplog: pytest.LogCaptureFixture) -> None:
    started(boot="a")

    found = started(boot="b", now=NOW)  # another boot without a stop

    assert found == Unclean(Reason.SYSTEM, NOW)
    assert messages(caplog) == [SYSTEM_WARNING]
    assert marker().read_text() == "b"
    assert last_unclean(now=NOW + 60) == found


def test_service_crash(caplog: pytest.LogCaptureFixture) -> None:
    started(boot="a")

    found = started(boot="a", now=NOW)  # the same boot without a stop

    assert found == Unclean(Reason.SERVICE, NOW)
    assert messages(caplog) == [SERVICE_WARNING]


@pytest.mark.parametrize("previous", ["", "a"])
def test_without_a_boot_id(previous: str) -> None:
    started(boot=previous)

    # without the boot ids it can't tell: the system is the likelier reason
    found = started(boot="", now=NOW)

    assert found == Unclean(Reason.SYSTEM, NOW)


def test_unreadable_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    marker().mkdir()  # a folder: read fails with another error than missing

    with pytest.raises(IsADirectoryError):  # and it can't be replaced either
        started(boot="a", now=NOW)

    assert last_unclean(now=NOW) == Unclean(Reason.SYSTEM, NOW)


def test_default_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unclean, "boot_id", lambda: "booted")

    started()

    assert marker().read_text() == "booted"


def test_files_in_a_new_folder(tmp_path: Path) -> None:
    folder = tmp_path / "data" / "misc"

    started(folder / "marker", folder / "record", boot="a")
    started(folder / "marker", folder / "record", boot="b", now=NOW)

    assert json.loads((folder / "record").read_text()) == {
        "reason": "system",
        "time": NOW,
    }
    stopped(folder / "marker")
    assert not (folder / "marker").exists()


def test_stopped_without_a_marker() -> None:
    stopped()  # e.g. the marker couldn't be written

    assert not marker().exists()


# ---------------------------------------------------------------- the record


def test_last_unclean_shown_for_a_while() -> None:
    started(boot="a")
    found = started(boot="b", now=NOW)

    assert last_unclean(now=NOW + SHOWN_FOR) == found
    assert last_unclean(now=NOW + SHOWN_FOR + 1) is None
    assert last_unclean(now=NOW - 1) is None  # the clock was set back


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"reason": "system"}',
        '{"reason": "other", "time": 1}',
        '{"reason": "system", "time": "x"}',
    ],
)
def test_last_unclean_broken_record(text: str) -> None:
    Path(paths.UNCLEAN_FILE).write_text(text)

    assert last_unclean(now=NOW) is None


@pytest.mark.parametrize(
    ("reason", "text"),
    [
        (Reason.SYSTEM, "Power cut or hang before 2026-12-04 15:14"),
        (Reason.SERVICE, "Service crash before 2026-12-04 15:14"),
    ],
)
def test_text(reason: Reason, text: str) -> None:
    assert Unclean(reason, NOW).text() == text


# ------------------------------------------------------------- the databases


def test_intact(tmp_path: Path) -> None:
    assert intact(database(tmp_path / "good.db")) is True
    assert intact(tmp_path / "missing.db") is True


def test_intact_not_a_database(tmp_path: Path) -> None:
    path = tmp_path / "photos.db"
    path.write_bytes(b"garbage" * 1000)

    assert intact(path) is False


def test_intact_broken_pages(tmp_path: Path) -> None:
    path = database(tmp_path / "stats.db")
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany(
            "INSERT INTO t VALUES (?)", [(str(i) * 100,) for i in range(500)]
        )
    data = bytearray(path.read_bytes())
    page = 4096
    data[2 * page : 3 * page] = b"\xff" * page  # a broken page of the table
    path.write_bytes(bytes(data))

    assert intact(path) is False


def test_intact_quick_check_finds_problems(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Rows:
        @staticmethod
        def fetchall() -> list[tuple[str]]:
            return [("row 1 missing from index",)]

    class Connection:
        def execute(self, query: str) -> Rows:
            assert query == "PRAGMA quick_check"
            return Rows()

        def close(self) -> None:
            pass

    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: Connection())
    path = tmp_path / "index.db"
    path.write_text("")

    assert intact(path) is False


def test_intact_other_errors_are_not_broken(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = database(tmp_path / "locked.db")
    path.chmod(0o000)
    try:
        result = intact(path)
    finally:
        path.chmod(0o644)

    assert result is None
    assert messages(caplog)[0].startswith(f"Can't check the database {path}: ")


def test_intact_special_characters(tmp_path: Path) -> None:
    path = database(tmp_path / "special ?#name.db")

    assert intact(path) is True


def test_move_aside(tmp_path: Path) -> None:
    path = database(tmp_path / "photos.db")
    (tmp_path / "photos.db-journal").write_text("journal")

    target = move_aside(path, NOW)

    assert target == tmp_path / "photos.db.broken-20261204-151430"
    assert target.exists()
    assert (tmp_path / "photos.db.broken-20261204-151430-journal").exists()
    assert sorted(file.name for file in tmp_path.iterdir()) == [
        "photos.db.broken-20261204-151430",
        "photos.db.broken-20261204-151430-journal",
    ]


def test_move_aside_now(tmp_path: Path) -> None:
    target = move_aside(database(tmp_path / "photos.db"))

    assert target.name.startswith("photos.db.broken-")


def test_check_databases(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    good = database(tmp_path / "stats.db")
    broken = tmp_path / "photos.db"
    broken.write_bytes(b"garbage" * 1000)
    users = tmp_path / "users.db"
    users.write_bytes(b"garbage" * 1000)

    moved = check_databases([broken, good, tmp_path / "missing.db"], users, NOW)

    target = tmp_path / "photos.db.broken-20261204-151430"
    assert moved == [target]
    assert not broken.exists()
    assert good.exists()
    assert users.exists()  # never moved: the WebUI would be open
    assert messages(caplog) == [
        BROKEN.format(broken, target),
        BROKEN_USERS.format(users),
    ]


def test_check_databases_default_users(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    users = tmp_path / "users.db"
    users.write_bytes(b"garbage" * 1000)
    monkeypatch.setattr(paths, "USERS_DB_FILE", str(users))

    assert check_databases([]) == []

    assert messages(caplog) == [BROKEN_USERS.format(users)]


def test_check_databases_all_good(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    good = database(tmp_path / "photos.db")

    assert check_databases([good], database(tmp_path / "users.db"), NOW) == []

    assert messages(caplog) == []
