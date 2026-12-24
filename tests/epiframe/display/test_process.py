import faulthandler
import logging
import os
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
    DisplayHung,
    DisplayProcess,
    copy_output,
    error_line,
)

# a fake ``python -m epiframe``: logs, then ends with ERROR / EXIT_CODE, or
# hangs (HANG) like a driver waiting for the panel, deaf to SIGTERM
SCRIPT = f"""
import faulthandler, os, signal, sys, time
print("2026-11-28 22:10:18 : Sending to display...")
marker = os.environ.get("HANG_ONCE")
if marker and not os.path.exists(marker):
    open(marker, "w").close()
    os.environ["HANG"] = "1"
if os.environ.get("HANG"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    faulthandler.register(signal.SIGUSR1, all_threads=True)
    print("waiting for the panel", flush=True)
    while True:
        time.sleep(0.1)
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
        self.values |= {"display_type": "SPI", "display": "epd7in5_V2"}

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


@pytest.fixture(autouse=True)
def script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / f"{MODULE}.py").write_text(SCRIPT)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    for name in ("ERROR", "EXIT_CODE", "HANG", "HANG_ONCE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records]


def make(*enabled: Icon, timeout: float = process.TIMEOUT) -> DisplayProcess:
    config = Settings(*enabled)
    return DisplayProcess(lambda: config, module=MODULE, timeout=timeout)


def test_defaults() -> None:
    display = DisplayProcess(Settings)

    assert display.python == sys.executable
    # not the whole epiframe command: it starts fast
    assert display.module == process.MODULE == "epiframe.display.process"
    # the lock wait and a refresh: a refresh takes about a minute at most
    assert display.timeout == process.TIMEOUT == 480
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


def test_show_overlays(
    caplog: pytest.LogCaptureFixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    make().show(Path("photo.bmp"), overlays=True)

    assert messages(caplog)[-1] == (
        f"arguments: ['show', '{tmp_path / 'photo.bmp'}', '--overlays']"
    )


def test_icon_changes_get_less_time(monkeypatch: pytest.MonkeyPatch) -> None:
    # a short refresh, and the photo change waits for the busy icon
    assert process.ICON_TIMEOUT == process.ICON_LOCK_TIMEOUT + 60 == 120
    monkeypatch.setenv("HANG", "1")
    monkeypatch.setattr(process, "ICON_TIMEOUT", 1)
    monkeypatch.setattr(process, "STACK_WAIT", 0.1)

    with pytest.raises(DisplayError, match=r"hung: stopped after 1 seconds$"):
        make(Icon.BUSY).change_icons(on=(Icon.BUSY,))


def test_icon_changes_never_get_more_than_the_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HANG", "1")
    monkeypatch.setattr(process, "STACK_WAIT", 0.1)

    with pytest.raises(DisplayError, match=r"hung: stopped after 0.5 seconds$"):
        make(Icon.BUSY, timeout=0.5).change_icons(on=(Icon.BUSY,))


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


def test_a_hung_process_logs_its_stack_and_is_killed(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HANG", "1")
    display = make(timeout=2)

    with pytest.raises(DisplayError, match=r"hung: stopped after 2 seconds$"):
        display.show(Path("photo.bmp"))

    logged = "\n".join(messages(caplog))
    assert "waiting for the panel" in logged
    assert "The display process doesn't respond, its stack:" in logged
    # where it hung, from faulthandler
    assert "most recent call first" in logged
    assert f"{MODULE}.py" in logged


def test_a_hung_photo_is_tried_again(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("HANG_ONCE", str(tmp_path / "hung"))
    monkeypatch.setattr(process, "STACK_WAIT", 0.1)
    display = make(timeout=2)

    display.show(Path("photo.bmp"))

    logged = messages(caplog)
    assert "Trying the display again..." in logged
    assert logged[-1].startswith("arguments: ['show'")
    assert len(display.durations) == 1  # the successful attempt only


def test_a_photo_that_hangs_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HANG", "1")
    monkeypatch.setattr(process, "STACK_WAIT", 0.1)
    display = make(timeout=0.5)

    with pytest.raises(DisplayHung, match=r"stopped after 0\.5 seconds"):
        display.show(Path("photo.bmp"))

    assert process.PHOTO_ATTEMPTS == 2
    assert not display.durations


def test_photo_timeout_follows_the_refreshes() -> None:
    config = Settings()
    display = DisplayProcess(lambda: config, module=MODULE)

    # nothing measured yet: the full time
    assert display.photo_timeout() == process.TIMEOUT
    display.durations.extend([10, 25, 12])
    # five times the longest
    assert display.photo_timeout() == 125
    display.durations.clear()
    display.durations.append(3)
    assert display.photo_timeout() == process.MIN_TIMEOUT == 120
    display.durations.append(200)
    assert display.photo_timeout() == process.TIMEOUT
    # the last ten only: a full refresh among them (full_refresh_every)
    display.durations.extend([5] * 10)
    assert display.photo_timeout() == process.MIN_TIMEOUT


def test_photo_timeout_after_a_change_of_the_display() -> None:
    config = Settings()
    display = DisplayProcess(lambda: config, module=MODULE)
    display.photo_timeout()
    display.durations.append(10)
    config.values["display"] = "epd13in3E"

    assert display.photo_timeout() == process.TIMEOUT
    assert not display.durations


def test_show_measures_the_refresh() -> None:
    display = make()

    display.show(Path("photo.bmp"))

    (duration,) = display.durations
    assert 0 < duration < 60


def test_a_hung_process_that_ends_after_the_stack_signal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # without the handler SIGUSR1 ends the process: no kill needed
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], text=True
    )
    monkeypatch.setattr(process, "STACK_WAIT", 30)

    process.stop_hung(child)

    assert child.returncode == -signal.SIGUSR1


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


@pytest.mark.parametrize(
    ("file", "arguments"), [("/data/photo.bmp", "'/data/photo.bmp'"), (None, "")]
)
def test_clean(
    file: str | None, arguments: str, caplog: pytest.LogCaptureFixture
) -> None:
    display = make()

    display.clean(None if file is None else Path(file))

    expected = f"['clean', {arguments}]" if arguments else "['clean']"
    assert f"arguments: {expected}" in messages(caplog)
    assert not display.durations  # not the time of a photo


def test_clear_is_a_cleaning_without_a_photo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("HANG_ONCE", str(tmp_path / "hung"))  # tried again
    monkeypatch.setattr(process, "STACK_WAIT", 0.1)

    make(timeout=2).clear()

    assert "Trying the display again..." in messages(caplog)
    assert messages(caplog)[-1] == "arguments: ['clean']"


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
def stack_dumps(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """``faulthandler.register``: the tests don't register SIGUSR1."""
    mock = MagicMock()
    monkeypatch.setattr(faulthandler, "register", mock)
    return mock


@pytest.fixture
def priorities(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """``os.nice``: the tests keep their priority."""
    mock = MagicMock()
    monkeypatch.setattr(os, "nice", mock)
    return mock


@pytest.fixture
def controller(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    handlers: MagicMock,
    stack_dumps: MagicMock,
    priorities: MagicMock,
) -> Iterator[MagicMock]:
    """The display controller class, for the frame in ``tmp_path``."""
    monkeypatch.chdir(tmp_path)  # the relative log file of the default config
    monkeypatch.setattr(paths, "CONFIG_FILE", str(tmp_path / "config.cfg"))
    mock: MagicMock = create_autospec(DisplayController)
    monkeypatch.setattr(process, "DisplayController", mock)
    yield mock
    setup_logging(console=False)


def test_main_show(
    controller: MagicMock,
    handlers: MagicMock,
    stack_dumps: MagicMock,
    priorities: MagicMock,
) -> None:
    assert process.main(["show", "/frame/photo.bmp"]) == 0

    controller.return_value.show.assert_called_once_with(
        Path("/frame/photo.bmp"), overlays=False
    )
    # the configuration of the frame
    assert controller.call_args.args[0]().get("display_type")
    # a refresh that has started finishes when systemd stops the service
    handlers.assert_called_once_with(signal.SIGTERM, signal.SIG_IGN)
    # a hung refresh logs its stack when the service asks
    stack_dumps.assert_called_once_with(signal.SIGUSR1, all_threads=True)
    # a driver waiting for the panel in a loop doesn't starve the service
    priorities.assert_called_once_with(process.NICE)
    assert process.NICE == 10


def test_main_show_overlays(controller: MagicMock) -> None:
    assert process.main(["show", "/frame/photo.bmp", "--overlays"]) == 0

    controller.return_value.show.assert_called_once_with(
        Path("/frame/photo.bmp"), overlays=True
    )


def test_main_without_lower_priority(
    controller: MagicMock, priorities: MagicMock
) -> None:
    priorities.side_effect = PermissionError("not allowed")

    assert process.main(["show", "/frame/photo.bmp"]) == 0

    controller.return_value.show.assert_called_once()


def test_main_icons(controller: MagicMock) -> None:
    arguments = ["icons", "--on", "busy", "--off", "error", "--off", "offline"]

    assert process.main(arguments) == 0

    controller.return_value.change_icons.assert_called_once_with(
        [Icon.BUSY], [Icon.ERROR, Icon.OFFLINE], lock_timeout=60
    )


@pytest.mark.parametrize(
    ("arguments", "file"),
    [([], None), (["/frame/photo.bmp"], Path("/frame/photo.bmp"))],
)
def test_main_clean(
    controller: MagicMock, arguments: list[str], file: Path | None
) -> None:
    assert process.main(["clean", *arguments]) == 0

    controller.return_value.clean.assert_called_once_with(file)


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
