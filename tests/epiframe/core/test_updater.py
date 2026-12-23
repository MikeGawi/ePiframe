import json
from pathlib import Path
from unittest.mock import patch

import pytest

from epiframe.config import paths
from epiframe.core import updater
from epiframe.core.updater import Result, Started
from epiframe.version import VERSION


def test_installed(tmp_path: Path) -> None:
    files = (tmp_path / "etc.service", tmp_path / "lib.service")

    assert not updater.installed(files)
    files[1].write_text("[Unit]")
    assert updater.installed(files)


@pytest.mark.parametrize(
    ("state", "running"),
    [("activating", True), ("active", True), ("inactive", False), ("failed", False)],
)
def test_running(state: str, running: bool) -> None:
    with patch("epiframe.core.system.systemd_property", return_value=state) as found:
        assert updater.running() is running

    found.assert_called_once_with("ActiveState", "epiframe-update.service")


def test_start() -> None:
    with (
        patch("epiframe.core.system.run", return_value=True) as run,
        patch("os.geteuid", return_value=1000),
    ):
        assert updater.start()

    run.assert_called_once_with(
        ["sudo", "-n", "systemctl", "--no-block", "start", "epiframe-update.service"]
    )


def test_log_tail(tmp_path: Path) -> None:
    path = tmp_path / "update.log"
    assert updater.log_tail(path) == ""
    path.write_text("".join(f"line {number}\n" for number in range(10)))

    assert updater.log_tail(path, 3) == "line 7\nline 8\nline 9"


def test_started() -> None:
    assert updater.started() is None
    assert not updater.in_progress()

    with patch("time.time", return_value=1000.0):
        updater.mark_started("v9.0.0")

    assert updater.started() == Started(VERSION, "v9.0.0", 1000.0)
    assert updater.in_progress()
    updater.clear_started()
    assert not updater.in_progress()


@pytest.mark.parametrize("content", ["{", "[]", '{"version": "v1"}'])
def test_damaged_mark(content: str) -> None:
    Path(paths.UPDATE_STARTED_FILE).write_text(content)

    assert updater.started() == Started("?", "?", 0.0)


def write_mark(version: str) -> None:
    Path(paths.UPDATE_STARTED_FILE).write_text(
        json.dumps({"version": version, "tag": "v9.0.0", "time": 1.0})
    )


def test_result_of_a_new_version() -> None:
    write_mark("v1.0.0")

    with patch.object(updater, "running", return_value=False):
        assert updater.result() == Result(
            True, f"ePiframe was updated from v1.0.0 to {VERSION}"
        )
        assert updater.result() is None  # told once


def test_result_of_the_same_version() -> None:
    write_mark(VERSION)

    with patch.object(updater, "running", return_value=False):
        found = updater.result()

    assert found == Result(
        False,
        f"the update to v9.0.0 didn't install it, {VERSION} runs"
        " (log: /var/log/epiframe-update.log)",
    )


def test_no_result_while_it_runs() -> None:
    write_mark("v1.0.0")

    with patch.object(updater, "running", return_value=True):
        assert updater.result() is None

    assert updater.in_progress()
