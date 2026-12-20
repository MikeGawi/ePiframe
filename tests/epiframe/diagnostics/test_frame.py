import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.config.property import ConfigError, ConfigWarning
from epiframe.core import system
from epiframe.diagnostics import frame
from epiframe.diagnostics.frame import (
    CONFIG_HINT,
    DISPLAY_HINT,
    DRIVE_HINT,
    FBI_HINT,
    I2C_HINT,
    IMAGEMAGICK_HINT,
    SPI_HINT,
    configuration,
    display_driver,
    display_settings,
    driver_file,
    google_drive,
    i2c,
    imagemagick,
    local_folder,
    panel,
    spi,
)
from epiframe.diagnostics.model import Level, error, ok, skipped, warning
from epiframe.display.controller import DisplayState, StateFile
from epiframe.sources.drive import FOLDER_TYPE, DriveClient, DriveFile
from tests.helpers.fake_drive import ROOT, FakeDrive
from tests.helpers.service_account import ACCOUNT, write_key

# ---------------------------------------------------------------- configuration


def test_configuration_valid(config: ConfigManager) -> None:
    config.set("convert_bin_path", sys.executable)
    config.set("fbi_bin_path", sys.executable)

    assert configuration(config) == ok("Valid")


def test_configuration_warnings(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    warnings = [ConfigWarning("first"), ConfigWarning("second")]
    monkeypatch.setattr(config, "check", lambda: warnings)

    assert configuration(config) == warning("first; second", CONFIG_HINT)


def test_configuration_error(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    def check() -> list[ConfigWarning]:
        raise ConfigError("Bad value")

    monkeypatch.setattr(config, "check", check)

    assert configuration(config) == error("Bad value", CONFIG_HINT)


# --------------------------------------------------------------------- display


def test_display_settings(config: ConfigManager) -> None:
    label = '7.5" V2, black and white, 800x480 (epd7in5_V2)'
    assert display_settings(config) == ok(label)


def test_display_settings_do_not_fit(config: ConfigManager) -> None:
    config.set("image_width", "640")
    config.set("epaper_color", "BW+Red")

    assert display_settings(config) == warning(
        "image_width and image_height are 640x480, not 800x480;"
        " epaper_color is BW+Red, not BW or Other or 4 grays",
        DISPLAY_HINT,
    )


def test_display_settings_not_compared(config: ConfigManager) -> None:
    config.set("display", "epd3in7")
    message = "epd3in7 isn't in the list of displays: not compared"
    assert display_settings(config) == skipped(message)
    config.set("display", "epd7in5_V2")
    config.set("image_width", "wide")  # the check of the configuration says it
    assert display_settings(config) == skipped("No valid size: not compared")
    config.set("display_type", "HDMI")
    assert display_settings(config) == skipped("Compared for e-Paper displays only")


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "lib"
    monkeypatch.setattr(paths, "LIBRARY_DIR", str(folder))
    return folder


def add_driver(library: Path, package: str, name: str) -> Path:
    path = library / package / f"{name}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("raise ImportError('never imported')\n")
    return path


def test_driver_file(library: Path, tmp_path: Path) -> None:
    path = add_driver(library, "waveshare_epd", "epd7in5_V2")
    other = add_driver(tmp_path / "other", "waveshare_epd", "epd2in13")

    assert driver_file("waveshare_epd", "epd7in5_V2") == path
    assert driver_file("waveshare_epd", "epd2in13", str(other.parents[1])) == other
    assert driver_file("waveshare_epd", "epd2in13") is None


def test_driver_file_on_the_python_path(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = add_driver(tmp_path / "site", "inky", "what")
    monkeypatch.syspath_prepend(str(tmp_path / "site"))

    assert driver_file("inky", "what") == path


def test_waveshare_driver(config: ConfigManager, library: Path) -> None:
    path = add_driver(library, "waveshare_epd", "epd7in5_V2")

    assert display_driver(config) == ok(f"waveshare_epd.epd7in5_V2 ({path})")


def test_waveshare_driver_missing(config: ConfigManager, library: Path) -> None:
    result = display_driver(config)

    assert result.level == Level.ERROR
    assert result.message == (
        f"waveshare_epd.epd7in5_V2 not found (library folder {library})"
    )
    assert "install.sh --update" in result.hint


def test_pimoroni_driver(config: ConfigManager, library: Path) -> None:
    config.set("epaper_type", "Pimoroni")
    config.set("display", "inky_uc8159")
    path = add_driver(library, "inky", "inky_uc8159")

    assert display_driver(config) == ok(f"inky.inky_uc8159 ({path})")


def test_pimoroni_driver_unknown(config: ConfigManager, library: Path) -> None:
    config.set("epaper_type", "pimoroni")
    config.set("display", "epd7in5_V2")

    assert display_driver(config) == error(
        "Unknown inky display 'epd7in5_V2'", CONFIG_HINT
    )


def test_hdmi_program(config: ConfigManager) -> None:
    config.set("display_type", "HDMI")
    config.set("fbi_bin_path", sys.executable)

    assert display_driver(config) == ok(f"fbi: {sys.executable}")


@pytest.mark.parametrize("name", ["missing", "folder"])
def test_hdmi_program_missing(config: ConfigManager, tmp_path: Path, name: str) -> None:
    (tmp_path / "folder").mkdir()
    path = str(tmp_path / name)
    config.set("display_type", "HDMI")
    config.set("fbi_bin_path", path)

    assert display_driver(config) == error(f"fbi not found at {path}", FBI_HINT)


def test_spi_with_hdmi(config: ConfigManager) -> None:
    config.set("display_type", "hdmi")

    assert spi(config) == skipped("Not used by an HDMI display")


@pytest.mark.parametrize(
    ("enabled", "expected"),
    [(True, ok("Enabled")), (False, error("Not enabled", SPI_HINT))],
)
def test_spi(
    config: ConfigManager,
    monkeypatch: pytest.MonkeyPatch,
    enabled: bool,
    expected: object,
) -> None:
    monkeypatch.setattr(frame, "spi_enabled", lambda: enabled)

    assert spi(config) == expected


@pytest.mark.parametrize(("kind", "display_type"), [("Waveshare", "SPI"), ("", "HDMI")])
def test_i2c_not_used(config: ConfigManager, kind: str, display_type: str) -> None:
    if kind:
        config.set("epaper_type", kind)
    config.set("display_type", display_type)

    assert i2c(config) == skipped("Used by Pimoroni displays only")


@pytest.mark.parametrize(
    ("present", "expected"),
    [(True, ok("Enabled")), (False, error("Not enabled", I2C_HINT))],
)
def test_i2c(
    config: ConfigManager,
    monkeypatch: pytest.MonkeyPatch,
    present: bool,
    expected: object,
) -> None:
    patterns: list[str] = []

    def has_devices(pattern: str) -> bool:
        patterns.append(pattern)
        return present

    config.set("epaper_type", "Pimoroni")
    monkeypatch.setattr(system, "has_devices", has_devices)

    assert i2c(config) == expected
    assert patterns == ["i2c-*"]


# ---------------------------------------------------------------------- photos


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (
            "Version: ImageMagick 6.9.11-60 Q16 arm 20500 https://imagemagick.org\n"
            "Copyright: (C) 1999-2021 ImageMagick Studio LLC\n",
            "ImageMagick 6.9.11-60",
        ),
        ("", "/usr/bin/convert"),
    ],
)
def test_imagemagick(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch, text: str, message: str
) -> None:
    commands: list[list[str]] = []

    def output(command: list[str]) -> str:
        commands.append(command)
        return text

    monkeypatch.setattr(system, "output", output)

    assert imagemagick(config) == ok(message)
    assert commands == [["/usr/bin/convert", "-version"]]


def test_imagemagick_missing(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(system, "output", lambda command: None)

    assert imagemagick(config) == error(
        "/usr/bin/convert doesn't run", IMAGEMAGICK_HINT
    )


def test_local_folder_not_used(config: ConfigManager) -> None:
    config.set("use_local", "0")

    assert local_folder(config) == skipped("Not used")


@pytest.fixture
def folder(config: ConfigManager, tmp_path: Path) -> Path:
    """The local folder of the configuration (not created)."""
    path = tmp_path / "library"
    config.set("local_path", str(path))
    return path


def test_local_folder(config: ConfigManager, folder: Path) -> None:
    (folder / "2024").mkdir(parents=True)

    assert local_folder(config) == ok(str(folder))


def test_local_folder_empty(config: ConfigManager, folder: Path) -> None:
    folder.mkdir()

    assert local_folder(config) == warning(f"{folder} is empty", "Copy photos into it.")


def test_local_folder_missing(config: ConfigManager, folder: Path) -> None:
    assert local_folder(config) == error(f"{folder} is not a folder", CONFIG_HINT)


def test_local_folder_relative(config: ConfigManager, tmp_path: Path) -> None:
    (tmp_path / "relative" / "a.jpg").mkdir(parents=True)
    config.set("local_path", "relative")

    assert local_folder(config) == ok(str(tmp_path / "relative"))


def test_local_folder_not_readable(
    config: ConfigManager, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder.mkdir()
    monkeypatch.setattr(os, "access", lambda path, mode: False)

    result = local_folder(config)

    assert result.level == Level.ERROR
    assert result.message == f"No permission to read {folder}"


@pytest.fixture
def drive(
    config: ConfigManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> FakeDrive:
    """Google Drive on with a key and the folder ``ROOT`` (shared)."""
    fake = FakeDrive()
    fake.files[ROOT] = DriveFile(ROOT, "Photos", FOLDER_TYPE)
    write_key(tmp_path / "drive_key.json")
    config.set("use_drive", "1")
    config.set("drive_folders", ROOT)
    keys: list[str] = []

    def from_key_file(key_file: str) -> FakeDrive:
        keys.append(key_file)
        return fake

    monkeypatch.setattr(DriveClient, "from_key_file", from_key_file)
    fake.keys = keys  # type: ignore[attr-defined]
    return fake


def test_google_drive_not_used(config: ConfigManager) -> None:
    assert google_drive(config) == skipped("Not used")


def test_google_drive(config: ConfigManager, drive: FakeDrive) -> None:
    assert google_drive(config) == ok(f"Readable by {ACCOUNT}: Photos")
    assert drive.keys == ["drive_key.json"]  # type: ignore[attr-defined]
    assert drive.queries == []  # nothing counted


def test_google_drive_folder_problem(config: ConfigManager, drive: FakeDrive) -> None:
    config.set("drive_folders", f"{ROOT},missing-folder-01")

    result = google_drive(config)

    assert result.level == Level.ERROR
    assert result.message == (
        f"missing-folder-01: Not found or not shared: share it with {ACCOUNT} as"
        " Viewer."
    )
    assert result.hint == DRIVE_HINT


def test_google_drive_general_problem(config: ConfigManager, drive: FakeDrive) -> None:
    drive.errors[ROOT] = ConnectionError("offline")

    result = google_drive(config)

    assert result.level == Level.ERROR
    assert result.message == "offline"


def test_google_drive_without_key(config: ConfigManager, drive: FakeDrive) -> None:
    config.set("drive_key_file", "missing.json")

    result = google_drive(config)

    assert result.level == Level.ERROR
    assert result.message.startswith("Key file missing.json: ")
    assert result.hint == DRIVE_HINT


def test_google_drive_invalid_key(
    config: ConfigManager, drive: FakeDrive, tmp_path: Path
) -> None:
    (tmp_path / "drive_key.json").write_text("{}")

    assert google_drive(config).level == Level.ERROR


def test_google_drive_without_folders(config: ConfigManager, drive: FakeDrive) -> None:
    config.set("drive_folders", "")

    assert google_drive(config) == error(
        "No Google Drive folder ID or link!", DRIVE_HINT
    )


# ------------------------------------------------------------------------ panel


def moment(day: int) -> int:
    return int(datetime(2026, 12, day, 12).timestamp())


@pytest.mark.parametrize(
    ("state", "text"),
    [
        (DisplayState(), "No refresh counted yet"),
        (
            DisplayState(full_total=9, partial_total=2, counted_from=moment(1)),
            "9 full and 2 partial since 2026-12-01",
        ),
        (
            DisplayState(full_total=9, counted_from=moment(1), cleaned=moment(11)),
            "9 full and 0 partial since 2026-12-01, cleaned 2026-12-11",
        ),
    ],
)
def test_panel(config: ConfigManager, state: DisplayState, text: str) -> None:
    StateFile(paths.DISPLAY_STATE_FILE).save(state)

    assert panel(config) == ok(text)


def test_panel_with_hdmi(config: ConfigManager) -> None:
    config.set("display_type", "HDMI")

    assert panel(config).level == Level.SKIPPED
