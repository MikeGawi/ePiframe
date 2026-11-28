"""Drives the display in a short-lived process (for the service).

The display libraries claim the GPIO lines when they are loaded and keep them
until the process ends (Waveshare's ``epdconfig`` creates its gpiozero pins on
import, ``module_exit`` doesn't free them). The service runs for days: if it
drove the display itself, it would hold the lines after its first refresh and
every manual command (``epiframe test-display``, ``epiframe redisplay``) would
fail with "GPIO busy". So the service runs every display change as ``python -P
-m epiframe.display.process show FILE | icons ...`` (1.x also used a process per
refresh): the lines are free again when it ends. The process takes the display
lock itself (:class:`~epiframe.display.controller.DisplayController`) and logs
to stdout only; its output is copied to the service's log, the error it ends
with is raised as :class:`DisplayError`. It loads only what the display needs
(not the whole ``epiframe`` command): it starts fast on a Pi Zero.
"""

import argparse
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import Protocol

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.config.property import ValueSource
from epiframe.core.logs import CONSOLE_ONLY_ENV, get_logger, log_line, setup_logging
from epiframe.display.base import DisplayError
from epiframe.display.controller import DisplayController
from epiframe.display.icons import Icon, enabled_icons

MODULE = "epiframe.display.process"
# the last line of a failed display process: the error, without the time
ERROR_PREFIX = "ePiframe display error: "

log = get_logger("display")


class PhotoDisplay(Protocol):
    """What the service needs: :class:`DisplayProcess` or a
    ``DisplayController``."""

    def show(self, file: Path) -> None: ...

    def change_icons(
        self, on: Collection[Icon] = (), off: Collection[Icon] = ()
    ) -> None: ...


def error_line(error: BaseException) -> str:
    """The line a display process prints when ``error`` ends it."""
    return f"{ERROR_PREFIX}{error}"


class DisplayProcess:
    """The calls of ``DisplayController`` (``show``, ``change_icons``), each
    run in a new process; ``settings`` returns the configuration."""

    def __init__(
        self,
        settings: Callable[[], ValueSource],
        python: str = sys.executable,
        module: str = MODULE,
    ) -> None:
        self.settings = settings
        self.python = python
        self.module = module

    def command(self, arguments: Sequence[str]) -> list[str]:
        return [self.python, "-P", "-m", self.module, *arguments]

    def show(self, file: Path) -> None:
        """Show the image ``file``; raise ``DisplayError`` when it fails."""
        self._run(["show", str(Path(file).absolute())])

    def change_icons(
        self, on: Collection[Icon] = (), off: Collection[Icon] = ()
    ) -> None:
        """Turn the status icons ``on`` and ``off``; raise ``DisplayError`` when
        it fails. Without enabled icons nothing runs (as in the controller)."""
        if not enabled_icons(self.settings()):
            return
        arguments = ["icons"]
        for option, icons in (("--on", on), ("--off", off)):
            for icon in icons:
                arguments += [option, Icon(icon).value]
        self._run(arguments)

    def _run(self, arguments: Sequence[str]) -> None:
        try:
            process = subprocess.Popen(  # noqa: S603 - argument list, no shell
                self.command(arguments),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                env=os.environ | {CONSOLE_ONLY_ENV: "1", "PYTHONUNBUFFERED": "1"},
            )
        except OSError as error:
            raise DisplayError(f"Can't start the display process: {error}") from error
        message = copy_output(process)
        code = process.wait()
        if code:
            raise DisplayError(
                message or f"The display process ended with exit code {code}"
            )


def copy_output(process: "subprocess.Popen[str]") -> str | None:
    """Log the lines of ``process`` until its output ends; return its error
    (the text of an :func:`error_line`, not logged)."""
    error = None
    if process.stdout is not None:
        with process.stdout:
            for line in process.stdout:
                text = line.rstrip("\n")
                if text.startswith(ERROR_PREFIX):
                    error = text.removeprefix(ERROR_PREFIX)
                else:
                    log_line(log, text)
    return error


# ------------------------------------------------------------- the process


def parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m epiframe.display.process",
        description="One display change of the ePiframe service.",
    )
    actions = parser.add_subparsers(dest="action", required=True, metavar="ACTION")
    show = actions.add_parser("show", help="show FILE (converted for the display)")
    show.add_argument("file", type=Path, metavar="FILE")
    icons = actions.add_parser("icons", help="turn status icons on and off")
    for option, verb in (("--on", "on"), ("--off", "off")):
        icons.add_argument(
            option,
            action="append",
            default=[],
            type=Icon,
            choices=list(Icon),
            metavar="ICON",
            help=f"turn ICON ({', '.join(Icon)}) {verb}; may be repeated",
        )
    return parser


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the display change in ``arguments`` (default: the command line) for
    the configuration of the frame; a failure ends with the error line."""
    namespace = parser().parse_args(arguments)
    # systemd stops the service with SIGTERM to all its processes: a refresh
    # that has started finishes (an interrupted one leaves the panel garbled)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    try:
        config = ConfigManager(paths.CONFIG_FILE, paths.CONFIG_FILE_DEFAULT)
        setup_logging(config.get("log_files"))
        controller = DisplayController(lambda: config)
        if namespace.action == "show":
            controller.show(namespace.file)
        else:
            controller.change_icons(namespace.on, namespace.off)
    except Exception as error:  # a vendor driver may raise anything
        print(error_line(error), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
