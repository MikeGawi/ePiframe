import logging
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from pytest_mock import MockerFixture

from epiframe.display import hdmi
from epiframe.display.base import Capability, DisplayError
from epiframe.display.hdmi import HdmiDisplay, HdmiPower


def executable(path: Path, script: str) -> str:
    path.write_text(f"#!/bin/sh\n{script}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture
def popen(mocker: MockerFixture) -> Any:
    """``subprocess.Popen``: the viewer keeps running (it shows the photo)."""
    mock = mocker.patch.object(subprocess, "Popen")
    mock.return_value.wait.side_effect = subprocess.TimeoutExpired("fbi", 2)
    return mock


@pytest.mark.parametrize(("uid", "sudo"), [(0, []), (1000, ["sudo", "-n"])])
def test_show_runs_viewer(
    tmp_path: Path, mocker: MockerFixture, popen: Any, uid: int, sudo: list[str]
) -> None:
    mocker.patch("os.geteuid", return_value=uid)
    run = mocker.patch.object(subprocess, "run")

    display = HdmiDisplay("/usr/bin/fbi", 2)
    display.show(tmp_path / "photo.bmp")

    # fbi takes over the console as root: through sudo -n for other users
    assert display.capabilities == {Capability.FULL, Capability.PARTIAL}
    assert run.call_args.args[0] == [*sudo, "pkill", "-KILL", "-x", "fbi"]
    assert popen.call_args.args[0] == [
        *sudo,
        "/usr/bin/fbi",
        "-vt",
        "2",
        "-noverbose",
        "-a",
        str(tmp_path / "photo.bmp"),
    ]
    assert popen.call_args.kwargs["start_new_session"] is True
    popen.return_value.wait.assert_called_once_with(hdmi.START_CHECK)


def test_other_viewer_runs_without_sudo(mocker: MockerFixture, popen: Any) -> None:
    mocker.patch("os.geteuid", return_value=1000)
    run = mocker.patch.object(subprocess, "run")

    HdmiDisplay("/opt/viewer", 1).show("photo.bmp")

    assert run.call_args.args[0][0] == "pkill"
    assert popen.call_args.args[0][0] == "/opt/viewer"


def test_viewer_that_fails_at_once(tmp_path: Path) -> None:
    viewer = executable(
        tmp_path / "epiframe-viewer",
        'echo "using a font" >&2; echo "access /dev/tty1: Permission denied" >&2;'
        " exit 1",
    )

    with pytest.raises(
        DisplayError,
        match=r"epiframe-viewer failed \(exit code 1\): access /dev/tty1: Permission"
        " denied$",
    ):
        HdmiDisplay(viewer, 1).show(tmp_path / "photo.bmp")


def test_viewer_that_fails_without_a_message(tmp_path: Path) -> None:
    viewer = executable(tmp_path / "epiframe-viewer", "exit 2")

    with pytest.raises(DisplayError, match=r"\(exit code 2\): no message$"):
        HdmiDisplay(viewer, 1).show(tmp_path / "photo.bmp")


def test_running_viewer_shows_the_photo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hdmi, "START_CHECK", 0.2)
    # still running after the check: it shows the photo (stopped by the next one)
    viewer = executable(tmp_path / "epiframe-viewer", "sleep 1")

    HdmiDisplay(viewer, 1).show(tmp_path / "photo.bmp")  # no error


def test_partial_refresh_is_a_new_image(tmp_path: Path, mocker: MockerFixture) -> None:
    show = mocker.patch.object(HdmiDisplay, "show")

    HdmiDisplay("/usr/bin/fbi", 2).show_partial(
        tmp_path / "new.png", tmp_path / "old.png"
    )

    show.assert_called_once_with(tmp_path / "new.png")


def test_show_with_real_process(tmp_path: Path) -> None:
    shown = tmp_path / "shown"
    # unique name: pkill stops every process of that name
    viewer = executable(tmp_path / "epiframe-viewer", f'echo "$@" > {shown}')

    HdmiDisplay(viewer, 1).show(tmp_path / "photo.bmp")

    for _ in range(200):
        if shown.exists() and shown.read_text():
            break
        time.sleep(0.01)
    assert shown.read_text().split() == [
        "-vt",
        "1",
        "-noverbose",
        "-a",
        str(tmp_path / "photo.bmp"),
    ]


def test_show_missing_viewer(tmp_path: Path) -> None:
    with pytest.raises(DisplayError, match=r"Can't start .*missing"):
        HdmiDisplay(str(tmp_path / "missing"), 1).show(tmp_path / "photo.bmp")


def test_long_viewer_name_is_cut_for_pkill(mocker: MockerFixture, popen: Any) -> None:
    run = mocker.patch.object(subprocess, "run")

    HdmiDisplay("/opt/a-very-long-viewer-name", 1).show("photo.bmp")

    assert run.call_args.args[0][-1] == "a-very-long-vie"


@pytest.fixture
def blank(tmp_path: Path) -> Path:
    return tmp_path / "blank"


@pytest.fixture
def vcgencmd(tmp_path: Path) -> tuple[str, Path]:
    """A fake vcgencmd: remembers the arguments, prints the stored state."""
    calls = tmp_path / "calls"
    state = tmp_path / "state"
    state.write_text("1")
    script = (
        f'echo "$@" >> {calls}\n'
        f'if [ -n "$2" ]; then echo "$2" > {state}; fi\n'
        f'echo "display_power=$(cat {state})"'
    )
    return executable(tmp_path / "vcgencmd", script), calls


def test_power_with_vcgencmd(vcgencmd: tuple[str, Path], blank: Path) -> None:
    command, calls = vcgencmd
    power = HdmiPower(command, blank)

    assert power.state() is True
    power.set(False)
    assert power.state() is False
    power.set(True)

    assert power.state() is True
    assert calls.read_text().splitlines() == [
        "display_power",
        "display_power 0",
        "display_power",
        "display_power 1",
        "display_power",
    ]
    assert blank.read_text() == hdmi.UNBLANK


def test_power_with_framebuffer_only(blank: Path, mocker: MockerFixture) -> None:
    mocker.patch("shutil.which", return_value=None)
    power = HdmiPower(blank=blank)

    assert power.state() is None
    power.set(False)

    assert blank.read_text() == hdmi.POWERDOWN
    assert power.state() is False


def test_power_vcgencmd_without_state_under_kms(tmp_path: Path, blank: Path) -> None:
    # under KMS vcgencmd answers, but doesn't know the state
    command = executable(tmp_path / "vcgencmd", 'echo "display_power=-1"')
    power = HdmiPower(command, blank)

    assert power.state() is None
    power.set(True)
    assert power.state() is True


def test_power_nothing_works(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="epiframe")
    power = HdmiPower(str(tmp_path / "missing"), tmp_path / "no" / "blank")

    power.set(False)

    assert power.state() is False
    assert "vcgencmd failed" in caplog.text
    assert "Framebuffer blanking not available" in caplog.text


def test_power_vcgencmd_timeout(blank: Path, mocker: MockerFixture) -> None:
    def timeout(*_args: Any, **_kwargs: Any) -> None:
        raise subprocess.TimeoutExpired("vcgencmd", hdmi.COMMAND_TIMEOUT)

    mocker.patch.object(subprocess, "run", timeout)

    assert HdmiPower("vcgencmd", blank).state() is None
