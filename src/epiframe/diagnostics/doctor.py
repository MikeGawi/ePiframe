"""All checks in the order they are shown, and ``epiframe doctor``."""

import shutil
import textwrap
from collections.abc import Sequence
from datetime import datetime

from epiframe.config.manager import ConfigManager
from epiframe.core.console import Say
from epiframe.diagnostics import frame, host
from epiframe.diagnostics.model import Check, Level, Report, Result, diagnose

CHECKS = (
    Check("Configuration", "Configuration", frame.configuration),
    Check("Display", "Display driver", frame.display_driver),
    Check("Display", "Display settings", frame.display_settings),
    Check("Display", "SPI", frame.spi),
    Check("Display", "I2C", frame.i2c),
    Check("Display", "Panel refreshes", frame.panel),
    Check("Photos", "ImageMagick", frame.imagemagick),
    Check("Photos", "Local folder", frame.local_folder),
    Check("Photos", "Google Drive", frame.google_drive),
    Check("Network", "Internet", host.internet),
    Check("Network", "Wi-Fi", host.wifi_link),
    Check("Network", "Wi-Fi power saving", host.wifi_power_save),
    Check("System", "Disk space", host.disk_space),
    Check("System", "Clock", host.clock),
    Check("System", "Power supply", host.power_supply),
    Check("System", "Temperature", host.temperature),
    Check("System", "Hardware watchdog", host.hardware_watchdog),
    Check("Service", "Service", host.service),
    Check("Service", "Service watchdog", host.service_watchdog),
    Check("Service", "Version", host.version),
    Check("Service", "Last stop", host.last_stop),
    Check("Service", "Plugins", host.plugins),
    Check("Service", "WebUI login", host.web_login),
    Check("Service", "WebUI certificate", host.web_certificate),
)

MARKS = {
    Level.OK: "OK",
    Level.WARNING: "WARN",
    Level.ERROR: "FAIL",
    Level.SKIPPED: "-",
}
MARK_WIDTH = max(map(len, MARKS.values()))
MIN_HINT_WIDTH = 40


def run(config: ConfigManager, checks: Sequence[Check] = CHECKS) -> Report:
    return diagnose(config, checks)


def summary(report: Report) -> str:
    """``2 problems, 1 warning`` or ``Everything is OK``."""
    errors, warnings = report.count(Level.ERROR), report.count(Level.WARNING)
    parts = [
        f"{count} {name}{'s' * (count != 1)}"
        for count, name in ((errors, "problem"), (warnings, "warning"))
        if count
    ]
    return ", ".join(parts) or "Everything is OK"


def checked_at(report: Report) -> str:
    """When the checks ran, e.g. ``2026-12-05 15:06``."""
    return datetime.fromtimestamp(report.time).strftime("%Y-%m-%d %H:%M")


def grouped(results: Sequence[Result]) -> list[tuple[str, list[Result]]]:
    """The results by group, in their order."""
    groups: dict[str, list[Result]] = {}
    for result in results:
        groups.setdefault(result.group, []).append(result)
    return list(groups.items())


def lines(report: Report, columns: int | None = None) -> list[str]:
    """The report as text, the checks grouped, the hints wrapped at
    ``columns`` (default: the width of the terminal)."""
    columns = columns or shutil.get_terminal_size().columns
    width = max((len(result.name) for result in report.results), default=0)
    text = [f"ePiframe {report.version} diagnostics, {checked_at(report)}"]
    for group, results in grouped(report.results):
        text += ["", group]
        for result in results:
            text += _result_lines(result, width, columns)
    return [*text, "", summary(report)]


def _result_lines(result: Result, width: int, columns: int) -> list[str]:
    mark = MARKS[result.level].center(MARK_WIDTH)
    text = [f"  [{mark}] {result.name:<{width}}  {result.message}"]
    if result.hint:
        indent = " " * (MARK_WIDTH + width + 7)
        text += textwrap.wrap(
            f"-> {result.hint}",
            width=max(columns, len(indent) + MIN_HINT_WIDTH),
            initial_indent=indent,
            subsequent_indent=indent + "   ",
            break_on_hyphens=False,
            break_long_words=False,
        )
    return text


class Doctor:
    """``epiframe doctor``: the checks in the console; exit code 1 for a
    problem (an error), 0 otherwise."""

    def __init__(self, config: ConfigManager, say: Say = print) -> None:
        self.config = config
        self.say = say

    def run(self) -> int:
        self.say("Checking the frame...")
        report = run(self.config)
        for line in lines(report):
            self.say(line)
        return int(report.level == Level.ERROR)
