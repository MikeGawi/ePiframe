"""Checks of the frame's own setup: configuration, display and photo sources."""

import os
import sys
from collections.abc import Collection
from datetime import datetime
from pathlib import Path

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.config.property import ConfigError
from epiframe.core import system
from epiframe.diagnostics.model import Finding, error, ok, skipped, warning
from epiframe.display import models, pimoroni, waveshare
from epiframe.display.controller import DisplayState, StateFile
from epiframe.display.options import DisplayType, EpaperType
from epiframe.display.system import spi_enabled
from epiframe.sources.drive import DriveClient, folder_ids
from epiframe.sources.drive_setup import KeyFileError, SetupReport, check, read_key

CONFIG_HINT = "Correct it on the WebUI Settings page or in config.cfg."
DISPLAY_HINT = (
    "Choose the display in the WebUI (Settings > Display > Choose the display) or"
    " see docs/DISPLAYS.md."
)
REINSTALL_HINT = (
    "Update ePiframe (sudo ./install.sh --update in the ePiframe folder, or the"
    " DEB package again), see INSTALL.md 'Update'."
)
SPI_HINT = "Enable it: sudo raspi-config nonint do_spi 0, then reboot."
I2C_HINT = (
    "Pimoroni Inky boards need it: sudo raspi-config nonint do_i2c 0, then reboot."
)
IMAGEMAGICK_HINT = (
    "Install it (sudo apt install imagemagick) or correct convert_bin_path."
)
FBI_HINT = "Install it (sudo apt install fbi) or correct fbi_bin_path."
DRIVE_HINT = (
    "Set Google Drive up again: epiframe setup-drive, or the Drive page of the"
    " WebUI Settings > Sources."
)


def _epaper(config: ConfigManager) -> str | None:
    """The maker of the e-Paper display, ``None`` for an HDMI display."""
    if DisplayType.is_hdmi(config.get("display_type")):
        return None
    if config.get("epaper_type").lower() == EpaperType.PIMORONI.lower():
        return EpaperType.PIMORONI
    return EpaperType.WAVESHARE


# --------------------------------------------------------------- configuration


def configuration(config: ConfigManager) -> Finding:
    try:
        warnings = config.check()
    except ConfigError as exception:
        return error(str(exception), CONFIG_HINT)
    if warnings:
        return warning("; ".join(map(str, warnings)), CONFIG_HINT)
    return ok("Valid")


# --------------------------------------------------------------------- display


def driver_file(package: str, name: str, directory: str | None = None) -> Path | None:
    """Where the display driver ``<package>.<name>`` is (the library folder of
    the installer first, as the display loads it), without importing it: the
    vendor modules take the GPIO lines on import."""
    folders = [directory or paths.LIBRARY_DIR, *sys.path]
    for folder in filter(None, folders):
        path = Path(folder, package, f"{name}.py")
        if path.is_file():
            return path
    return None


def display_driver(config: ConfigManager) -> Finding:
    maker = _epaper(config)
    if maker is None:
        return _program(config.get("fbi_bin_path"), "fbi", FBI_HINT)
    name = config.get("display")
    if maker == EpaperType.PIMORONI:
        return _driver(pimoroni.PACKAGE, name, pimoroni.CLASSES)
    return _driver(waveshare.PACKAGE, name)


def _driver(package: str, name: str, known: Collection[str] | None = None) -> Finding:
    if known is not None and name not in known:
        return error(f"Unknown {package} display {name!r}", CONFIG_HINT)
    path = driver_file(package, name)
    if path is None:
        return error(
            f"{package}.{name} not found (library folder {paths.LIBRARY_DIR})",
            f"Check the display setting; if it is right: {REINSTALL_HINT}",
        )
    return ok(f"{package}.{name} ({path})")


def display_settings(config: ConfigManager) -> Finding:
    """Whether the size and the colors fit the display driver."""
    if _epaper(config) is None:
        return skipped("Compared for e-Paper displays only")
    if not models.of_driver(config):
        name = config.get("display")
        return skipped(f"{name} isn't in the list of displays: not compared")
    problems = models.mismatches(config)
    if problems:
        return warning("; ".join(problems), DISPLAY_HINT)
    model = models.current(config)
    return ok(model.label) if model else skipped("No valid size: not compared")


def _program(path: str, name: str, hint: str) -> Finding:
    if os.access(path, os.X_OK) and Path(path).is_file():
        return ok(f"{name}: {path}")
    return error(f"{name} not found at {path}", hint)


def spi(config: ConfigManager) -> Finding:
    if _epaper(config) is None:
        return skipped("Not used by an HDMI display")
    return ok("Enabled") if spi_enabled() else error("Not enabled", SPI_HINT)


def i2c(config: ConfigManager) -> Finding:
    if _epaper(config) != EpaperType.PIMORONI:
        return skipped("Used by Pimoroni displays only")
    if system.has_devices("i2c-*"):
        return ok("Enabled")
    return error("Not enabled", I2C_HINT)


def panel(config: ConfigManager) -> Finding:
    """How many times the e-Paper panel was refreshed (makers give their life in
    refreshes)."""
    if _epaper(config) is None:
        return skipped("Counted for e-Paper displays only")
    return ok(panel_text(StateFile(paths.DISPLAY_STATE_FILE).read()))


def panel_text(state: DisplayState) -> str:
    if not state.counted_from:
        return "No refresh counted yet"
    text = (
        f"{state.full_total} full and {state.partial_total} partial since"
        f" {_day(state.counted_from)}"
    )
    return f"{text}, cleaned {_day(state.cleaned)}" if state.cleaned else text


def _day(when: int) -> str:
    return datetime.fromtimestamp(when).strftime("%Y-%m-%d")


# ---------------------------------------------------------------------- photos


def imagemagick(config: ConfigManager) -> Finding:
    path = config.get("convert_bin_path")
    text = system.output([path, "-version"])
    if text is None:
        return error(f"{path} doesn't run", IMAGEMAGICK_HINT)
    # Version: ImageMagick 6.9.11-60 Q16 arm 20500 https://imagemagick.org
    words = (text.splitlines() or [""])[0].removeprefix("Version:").split()
    return ok(" ".join(words[:2]) or path)


def local_folder(config: ConfigManager) -> Finding:
    if not config.getint("use_local"):
        return skipped("Not used")
    folder = Path(config.get("local_path")).absolute()
    if not folder.is_dir():
        return error(f"{folder} is not a folder", CONFIG_HINT)
    if not os.access(folder, os.R_OK | os.X_OK):
        return error(
            f"No permission to read {folder}",
            "Let the user of the ePiframe service read it (chmod / chown).",
        )
    if next(folder.iterdir(), None) is None:
        return warning(f"{folder} is empty", "Copy photos into it.")
    return ok(str(folder))


def google_drive(config: ConfigManager) -> Finding:
    if not config.getint("use_drive"):
        return skipped("Not used")
    key_file = config.get("drive_key_file")
    try:
        key = read_key(key_file)
    except (OSError, KeyFileError) as exception:
        return error(f"Key file {key_file}: {exception}", DRIVE_HINT)
    try:
        folders = folder_ids(config.get("drive_folders"))
    except ValueError as exception:
        return error(str(exception), DRIVE_HINT)
    client = DriveClient.from_key_file(key_file)
    return _drive_finding(check(client, folders, key, extensions=None))


def _drive_finding(report: SetupReport) -> Finding:
    problems = _drive_problems(report)
    if problems:
        return error(problems, DRIVE_HINT)
    names = ", ".join(item.name or item.folder for item in report.folders)
    return ok(f"Readable by {report.account}: {names}")


def _drive_problems(report: SetupReport) -> str:
    """The problem of the whole check, else those of the folders."""
    if report.problem:
        return report.problem
    failed = [item for item in report.folders if item.problem]
    return " ".join(f"{item.folder}: {item.problem}" for item in failed)
