import logging
import runpy
import signal
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, create_autospec

import pytest

from epiframe.config import paths
from epiframe.core.logs import CONSOLE_ONLY_ENV, setup_logging
from epiframe.display import process
from epiframe.display.base import DisplayError
from epiframe.display.controller import DisplayController
from epiframe.display.icons import Icon
from epiframe.display.process import (
    ERROR_PREFIX,
    DisplayProcess,
    copy_output,
    error_line,
)

# a fake ``python -m epiframe``: logs, then ends with ERROR / EXIT_CODE
SCRIPT = f"""
import os, sys
print("2026-11-28 22:10:18 : Sending to display...")
print("console only:", os.environ.get("{CONSOLE_ONLY_ENV}"))
print("arguments:", sys.argv[1:])
if os.environ.get("ERROR"):
    print("{ERROR_PREFIX}" + os.environ["ERROR"])
sys.exit(int(os.environ.get("EXIT_CODE", "0")))
"""

MODULE = "fake_epiframe"


class Settings:
    """A configuration with the icon entries (``ValueSource``)."""

    def __init__(self, *enabled: Icon) -> None:
        self.values = {icon.setting: str(int(icon in enabled)) for icon in Icon}

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


@pytest.fixture(autouse=True)
def script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / f"{MODULE}.py").write_text(SCRIPT)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    for name in ("ERROR", "EXIT_CODE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records]


def make(*enabled: Icon) -> DisplayProcess:
    config = Settings(*enabled)
    return DisplayProcess(lambda: config, module=MODULE)


def test_defaults() -> None:
    display = DisplayProcess(Settings)

    assert display.python == sys.executable
    # not the whole epiframe command: it starts fast
    assert display.module == process.MODULE == "epiframe.display.process"
    # -P: the working directory is not on the import path
    assert display.command(["show", "a.bmp"]) == [
        sys.executable,
        "-P",
        "-m",
        "epiframe.display.process",
        "show",
        "a.bmp",
    ]


def test_show_runs_a_process_and_logs_its_output(
    caplog: pytest.LogCaptureFixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    make().show(Path("photo.bmp"))

    # the file is absolute: the process doesn't depend on the working directory
    assert messages(caplog) == [
        "2026-11-28 22:10:18 : Sending to display...",
        "console only: 1",
        f"arguments: ['show', '{tmp_path / 'photo.bmp'}']",
    ]
    assert {record.name for record in caplog.records} == {"epiframe.display"}


def test_change_icons_arguments(caplog: pytest.LogCaptureFixture) -> None:
    make(Icon.BUSY).change_icons(on=(Icon.ERROR,), off=(Icon.BUSY, Icon.OFFLINE))

    assert (
        "arguments: ['icons', '--on', 'error', '--off', 'busy', '--off', 'offline']"
    ) in messages(caplog)


def test_no_process_without_enabled_icons(caplog: pytest.LogCaptureFixture) -> None:
    make().change_icons(on=(Icon.BUSY,))

    assert messages(caplog) == []


def test_the_error_of_the_process_is_raised_not_logged(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ERROR", "GPIO busy")
    monkeypatch.setenv("EXIT_CODE", "1")

    with pytest.raises(DisplayError, match=r"^GPIO busy$"):
        make().show(Path("photo.bmp"))

    assert not any(ERROR_PREFIX in message for message in messages(caplog))


def test_exit_code_without_an_error_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXIT_CODE", "3")

    with pytest.raises(DisplayError, match="ended with exit code 3"):
        make().show(Path("photo.bmp"))


def test_a_process_that_cant_start() -> None:
    display = DisplayProcess(Settings, python="/nonexistent/python")

    with pytest.raises(DisplayError, match="Can't start the display process"):
        display.show(Path("photo.bmp"))


def test_copy_output_without_pipe(caplog: pytest.LogCaptureFixture) -> None:
    child = subprocess.Popen(
        [sys.executable, "-c", "pass"], stdout=subprocess.DEVNULL, text=True
    )

    assert copy_output(child) is None
    assert child.wait() == 0
    assert caplog.records == []


def test_error_line() -> None:
    assert error_line(OSError("GPIO busy")) == ERROR_PREFIX + "GPIO busy"


# ------------------------------------------------------------- the process


@pytest.fixture
def handlers(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """``signal.signal``: the tests don't ignore SIGTERM."""
    mock = MagicMock()
    monkeypatch.setattr(signal, "signal", mock)
    return mock


@pytest.fixture
def controller(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, handlers: MagicMock
) -> Iterator[MagicMock]:
    """The display controller class, for the frame in ``tmp_path``."""
    monkeypatch.setattr(paths, "CONFIG_FILE", str(tmp_path / "config.cfg"))
    mock: MagicMock = create_autospec(DisplayController)
    monkeypatch.setattr(process, "DisplayController", mock)
    yield mock
    setup_logging(console=False)


def test_main_show(controller: MagicMock, handlers: MagicMock) -> None:
    assert process.main(["show", "/frame/photo.bmp"]) == 0

    controller.return_value.show.assert_called_once_with(Path("/frame/photo.bmp"))
    # the configuration of the frame
    assert controller.call_args.args[0]().get("display_type")
    # a refresh that has started finishes when systemd stops the service
    handlers.assert_called_once_with(signal.SIGTERM, signal.SIG_IGN)


def test_main_icons(controller: MagicMock) -> None:
    arguments = ["icons", "--on", "busy", "--off", "error", "--off", "offline"]

    assert process.main(arguments) == 0

    controller.return_value.change_icons.assert_called_once_with(
        [Icon.BUSY], [Icon.ERROR, Icon.OFFLINE]
    )


def test_main_error_is_the_last_line(
    controller: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    controller.return_value.show.side_effect = OSError("GPIO busy")

    assert process.main(["show", "photo.bmp"]) == 1

    assert capsys.readouterr().out.splitlines()[-1] == error_line(OSError("GPIO busy"))


@pytest.mark.parametrize("arguments", [[], ["icons", "--on", "clock"]])
def test_main_wrong_arguments(controller: MagicMock, arguments: list[str]) -> None:
    with pytest.raises(SystemExit):
        process.main(arguments)

    controller.assert_not_called()


def test_runs_as_a_module() -> None:
    result = subprocess.run(  # noqa: S603 - argument list, no shell
        [sys.executable, "-P", "-m", process.MODULE, "--help"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0
    assert result.stdout.startswith("usage: python -m epiframe.display.process")


# runpy imports the module again as __main__ (it is in sys.modules already)
@pytest.mark.filterwarnings("ignore:.*found in sys.modules:RuntimeWarning")
def test_main_when_run_as_a_module(
    controller: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "argv", [process.MODULE, "--help"])

    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module(process.MODULE, run_name="__main__")

    assert exit_info.value.code == 0
