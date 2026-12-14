from collections.abc import Collection
from pathlib import Path
from unittest.mock import MagicMock, create_autospec, patch

import pytest

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.display.base import DisplayError
from epiframe.display.icons import Icon
from epiframe.display.process import DisplayProcess
from epiframe.update import busy
from epiframe.update.busy import busy_icon

BUSY = (Icon.BUSY,)
Change = tuple[Collection[Icon], Collection[Icon]]


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ConfigManager:
    monkeypatch.chdir(tmp_path)
    config = ConfigManager(tmp_path / "config.cfg", paths.CONFIG_FILE_DEFAULT)
    config.set("busy_icon", "1")
    return config


@pytest.fixture
def display() -> MagicMock:
    mock: MagicMock = create_autospec(DisplayProcess, instance=True)
    return mock


def changes(display: MagicMock) -> list[Change]:
    calls = display.change_icons.call_args_list
    return [(call.kwargs["on"], call.kwargs["off"]) for call in calls]


def test_the_photo_ends_the_icon(config: ConfigManager, display: MagicMock) -> None:
    with busy_icon(config, display):
        assert changes(display) == [(BUSY, ())]

    assert changes(display) == [(BUSY, ())]


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_a_failure_takes_it_off(
    config: ConfigManager, display: MagicMock, error: type[BaseException]
) -> None:
    with pytest.raises(error), busy_icon(config, display):
        raise error

    assert changes(display) == [(BUSY, ()), ((), BUSY)]


def test_icon_off(config: ConfigManager, display: MagicMock) -> None:
    config.set("busy_icon", "0")
    config.set("offline_icon", "1")

    with busy_icon(config, display):
        pass

    assert changes(display) == []


def test_display_error_does_not_stop_the_photo(
    config: ConfigManager, display: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    display.change_icons.side_effect = DisplayError("no SPI")
    done = []

    with busy_icon(config, display):
        done.append(True)

    assert done
    assert "Error showing the busy icon: no SPI" in caplog.text


def test_own_process(config: ConfigManager) -> None:
    """This process must not load the display library."""
    with (
        patch.object(busy, "DisplayProcess", autospec=True) as process,
        busy_icon(config),
    ):
        pass

    assert process.call_args.args[0]() is config
    process.return_value.change_icons.assert_called_once_with(on=BUSY, off=())
