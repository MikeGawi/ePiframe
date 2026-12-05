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

A display change that hangs (e.g. a vendor driver waiting forever for the busy
line of the panel) would block the service's photo changes until a restart, so
the process is stopped after :data:`TIMEOUT` seconds: first it is asked to log
the stack of its threads (``faulthandler`` on SIGUSR1, to find where it hung),
then killed (it ignores SIGTERM). Its GPIO lines and the display lock are freed
when it ends; the next refresh initializes the panel again. A status icon
change gets less time (:data:`ICON_TIMEOUT`): it is a short refresh, and the
photo change waits for the busy icon.

The process runs at a low priority (:data:`NICE`): some vendor drivers wait
for the busy line of the panel in a loop without a pause (Waveshare
``ReadBusy``), which takes all the CPU of a Raspberry Pi Zero while a panel
doesn't answer - the network connections of the service then time out.
"""

import argparse
import faulthandler
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Collection, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Protocol

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.config.property import ValueSource
from epiframe.core.logs import CONSOLE_ONLY_ENV, get_logger, log_line, setup_logging
from epiframe.display.base import DisplayError
from epiframe.display.controller import LOCK_TIMEOUT, DisplayController
from epiframe.display.icons import Icon, enabled_icons

MODULE = "epiframe.display.process"
# the last line of a failed display process: the error, without the time
ERROR_PREFIX = "ePiframe display error: "
# seconds: the wait for the display lock and a refresh (about a minute at most)
TIMEOUT = LOCK_TIMEOUT + 180
# seconds for a status icon change: a shorter wait for the display lock (another
# refresh: a photo takes about a minute at most) and a minute for the refresh
ICON_LOCK_TIMEOUT = 60
ICON_TIMEOUT = ICON_LOCK_TIMEOUT + 60
NICE = 10  # the priority of the process: lower than the service's
STACK_WAIT = 3  # seconds for a hung process to log its stack before the kill
STACK_SIGNAL = signal.SIGUSR1  # asks the process to log the stack of its threads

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
        timeout: float = TIMEOUT,
    ) -> None:
        self.settings = settings
        self.python = python
        self.module = module
        self.timeout = timeout

    def command(self, arguments: Sequence[str]) -> list[str]:
        return [self.python, "-P", "-m", self.module, *arguments]

    def show(self, file: Path) -> None:
        """Show the image ``file``; raise ``DisplayError`` when it fails."""
        self._run(["show", str(Path(file).absolute())], self.timeout)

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
        self._run(arguments, min(self.timeout, ICON_TIMEOUT))

    def _run(self, arguments: Sequence[str], timeout: float) -> None:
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
        code, message = self._wait(process, timeout)
        if code:
            raise DisplayError(
                message or f"The display process ended with exit code {code}"
            )

    def _wait(
        self, process: "subprocess.Popen[str]", timeout: float
    ) -> tuple[int, str | None]:
        """Log the output of ``process`` until it ends; return its exit code
        and error. A hung process is stopped (``DisplayError``)."""
        errors: list[str | None] = []
        output = threading.Thread(
            target=lambda: errors.append(copy_output(process)), daemon=True
        )
        output.start()
        try:
            code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            stop_hung(process)
            raise DisplayError(
                f"The display process hung: stopped after {timeout:g} seconds"
            ) from None
        finally:
            output.join()
        return code, errors[0]  # the output ends with the process


def stop_hung(process: "subprocess.Popen[str]") -> None:
    """Have the hung ``process`` log its stack, then kill it."""
    log.error("The display process doesn't respond, its stack:")
    process.send_signal(STACK_SIGNAL)
    with suppress(subprocess.TimeoutExpired):
        process.wait(STACK_WAIT)  # the dump doesn't end it: give it time to log
    process.kill()
    process.wait()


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


def lower_priority(nice: int = NICE) -> None:
    """Lower the priority of this process by ``nice`` (it may fail: ignored)."""
    with suppress(OSError):
        os.nice(nice)


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the display change in ``arguments`` (default: the command line) for
    the configuration of the frame; a failure ends with the error line."""
    namespace = parser().parse_args(arguments)
    # systemd stops the service with SIGTERM to all its processes: a refresh
    # that has started finishes (an interrupted one leaves the panel garbled)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    lower_priority()
    # a hung refresh logs where it waits before the service kills it
    faulthandler.register(STACK_SIGNAL, all_threads=True)
    try:
        config = ConfigManager(paths.CONFIG_FILE, paths.CONFIG_FILE_DEFAULT)
        setup_logging(config.get("log_files"))
        controller = DisplayController(lambda: config)
        if namespace.action == "show":
            controller.show(namespace.file)
        else:
            controller.change_icons(
                namespace.on, namespace.off, lock_timeout=ICON_LOCK_TIMEOUT
            )
    except Exception as error:  # a vendor driver may raise anything
        print(error_line(error), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
